"""Super+R must reach every PC through the installer, exactly once."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"
BOOT = ROOT / "packaging" / "jugoo-overlay" / "patches" / "jugoo_aidycos_boot.py"

WHEEL = "bind = SUPER, R, exec, jugoo action app-wheel"


def _slice(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    finish = text.index(end, begin)
    return text[begin:finish]


def _snippets() -> tuple[str, str]:
    text = INSTALLER.read_text(encoding="utf-8")
    detect = _slice(
        text,
        "  # Super+R opens the quick-access app wheel.",
        "  # Super+C is reserved for Cursor",
    )
    repair = _slice(
        text,
        '    if [[ -f "${HYPR_CONF}" ]] && grep -qE "${_wheel_re}" "${HYPR_CONF}"; then',
        "    if grep -qE '^[[:space:]]*bind[[:space:]]*=[[:space:]]*SUPER,[[:space:]]*C,",
    )
    return detect, repair


def _run(aidycos_conf: str, hypr_conf: str | None) -> tuple[int, str]:
    """Run detection then repair; return (missing, resulting aidycos.conf)."""
    detect, repair = _snippets()
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        aidycos = tmp_path / "aidycos.conf"
        hypr = tmp_path / "hyprland.conf"
        aidycos.write_text(aidycos_conf, encoding="utf-8")
        if hypr_conf is not None:
            hypr.write_text(hypr_conf, encoding="utf-8")
        script = (
            "set -euo pipefail\n"
            f'HYPR_AIDYCOS_CONF="{aidycos}"\n'
            f'HYPR_CONF="{hypr}"\n'
            "missing=0\n"
            f"{detect}\n"
            'echo "MISSING=${missing}"\n'
            'if [[ "${missing}" == 1 ]]; then\n'
            f"{repair}\n"
            "fi\n"
        )
        result = subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        missing = int(result.stdout.split("MISSING=")[1].split()[0])
        return missing, aidycos.read_text(encoding="utf-8")


class AppWheelBindTests(unittest.TestCase):
    def test_fresh_template_has_wheel_bind(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn(f"{WHEEL}\nbind = SUPER, E, exec, aidycexplorer", text)

    def test_adds_bind_when_missing_everywhere(self) -> None:
        missing, conf = _run("bind = SUPER, E, exec, x\n", "# empty\n")
        self.assertEqual(missing, 1)
        self.assertEqual(conf.count(WHEEL), 1)

    def test_adds_bind_when_hyprland_conf_is_absent(self) -> None:
        missing, conf = _run("bind = SUPER, E, exec, x\n", None)
        self.assertEqual(missing, 1)
        self.assertEqual(conf.count(WHEEL), 1)

    def test_does_not_add_when_jugoo_block_owns_it(self) -> None:
        missing, conf = _run("bind = SUPER, E, exec, x\n", f"{WHEEL}\n")
        self.assertEqual(missing, 0)
        self.assertEqual(conf.count(WHEEL), 0)

    def test_removes_duplicate_when_both_define_it(self) -> None:
        missing, conf = _run(f"bind = SUPER, E, exec, x\n{WHEEL}\n", f"{WHEEL}\n")
        self.assertEqual(missing, 1)
        self.assertEqual(conf.count(WHEEL), 0)
        self.assertIn("SUPER, E", conf)

    def test_keeps_single_bind_when_only_aidycos_has_it(self) -> None:
        missing, conf = _run(f"bind = SUPER, E, exec, x\n{WHEEL}\n", "# empty\n")
        self.assertEqual(missing, 0)
        self.assertEqual(conf.count(WHEEL), 1)

    def test_respects_users_own_super_r_bind(self) -> None:
        missing, conf = _run("bind = SUPER, E, exec, x\n", "bind = SUPER, R, exec, mi-app\n")
        self.assertEqual(missing, 0)
        self.assertEqual(conf.count(WHEEL), 0)


class BootTreeChoiceTests(unittest.TestCase):
    def test_boot_prefers_opt_when_it_has_host_identity(self) -> None:
        text = BOOT.read_text(encoding="utf-8")
        user_first = (
            'if (USER_JUGOO / "shell/widgets/barra/host_identity.py").is_file():\n'
            "    JUGOO_DIR = USER_JUGOO\n"
        )
        self.assertNotIn(user_first, text)
        self.assertIn('(OPT_JUGOO / "shell/widgets/barra/host_identity.py").is_file()', text)


if __name__ == "__main__":
    unittest.main()
