"""The pinned AidyC dock button must not light up for AidyCExplorer & co."""

from __future__ import annotations

import importlib.util
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# Upstream Jugoo ``shell/models.py`` matching code, as shipped before the patch.
UPSTREAM_MODELS = '''
from pathlib import Path


def application_identity_keys(application):
    keys = {application.id.casefold()}
    if application.wm_class.strip():
        keys.add(application.wm_class.casefold().strip())
    if "." in application.id:
        keys.add(application.id.rsplit(".", 1)[-1].casefold())
    stem = Path(application.desktop_path).stem if application.desktop_path else ""
    if stem:
        keys.add(stem.casefold())
    return frozenset(key for key in keys if key)


def window_matches_application(window, application) -> bool:
    class_key = window.app_class.casefold().strip()
    if not class_key:
        return False
    identities = application_identity_keys(application)
    if class_key in identities:
        return True
    for identity in identities:
        if len(identity) < 4:
            continue
        if identity in class_key or class_key in identity:
            return True
    return False
'''


@dataclass
class App:
    id: str
    wm_class: str = ""
    desktop_path: str = ""


@dataclass
class Win:
    app_class: str


def _load_overlay_install():
    spec = importlib.util.spec_from_file_location(
        "jugoo_overlay_install_window_matching",
        ROOT / "packaging" / "jugoo-overlay" / "install.py",
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _patched_models():
    overlay = _load_overlay_install()
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        models = root / "shell" / "models.py"
        models.parent.mkdir(parents=True)
        models.write_text(UPSTREAM_MODELS, encoding="utf-8")
        overlay.install_strict_window_matching(root)
        # Second run must be a no-op.
        overlay.install_strict_window_matching(root)
        text = models.read_text(encoding="utf-8")
    namespace: dict = {}
    exec(compile(text, "models.py", "exec"), namespace)
    return text, namespace


class DockWindowMatchingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.text, ns = _patched_models()
        cls.matches = staticmethod(ns["window_matches_application"])

    def test_patch_replaces_bare_substring(self) -> None:
        self.assertNotIn("identity in class_key or class_key in identity", self.text)
        self.assertEqual(self.text.count("def _contains_as_word"), 1)

    def test_aidyc_does_not_claim_sibling_apps(self) -> None:
        aidyc = App("aidyc", wm_class="aidyc", desktop_path="/usr/share/applications/aidyc.desktop")
        for other in ("aidycexplorer", "aidychat", "aidycai", "aidycalc", "AidyCExplorer"):
            with self.subTest(window=other):
                self.assertFalse(self.matches(Win(other), aidyc))
        self.assertTrue(self.matches(Win("aidyc"), aidyc))

    def test_explorer_does_not_claim_aidyc_window(self) -> None:
        explorer = App("aidycexplorer", wm_class="aidycexplorer")
        self.assertTrue(self.matches(Win("aidycexplorer"), explorer))
        self.assertFalse(self.matches(Win("aidyc"), explorer))

    def test_qualified_and_suffixed_classes_still_match(self) -> None:
        dolphin = App("org.kde.dolphin", wm_class="dolphin")
        self.assertTrue(self.matches(Win("org.kde.dolphin"), dolphin))
        firefox = App("firefox")
        self.assertTrue(self.matches(Win("firefox-esr"), firefox))
        self.assertTrue(self.matches(Win("org.mozilla.firefox"), firefox))
        chrome = App("google-chrome", desktop_path="/usr/share/applications/google-chrome.desktop")
        self.assertTrue(self.matches(Win("google-chrome-stable"), chrome))
        self.assertFalse(self.matches(Win("org.kde.dolphin"), firefox))


if __name__ == "__main__":
    unittest.main()
