"""The profile must not keep aidycos-*.sources that duplicate the system's own
Debian sources: apt downloads every index twice and warns "configurado varias
veces" on each update, which is slow on modest PCs."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"
FUNCTIONS = (
    "apt_source_entries",
    "apt_source_redundant",
    "prune_redundant_aidycos_sources",
    "ensure_source",
)

AIDYCOS_DEBIAN = """Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie trixie-updates
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg

Types: deb
URIs: http://security.debian.org/debian-security
Suites: trixie-security
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
"""

SYSTEM_DEBIAN_HTTPS = AIDYCOS_DEBIAN.replace("http://", "https://")

AIDYCOS_BACKPORTS = """Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie-backports
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
"""


def functions_source() -> str:
    text = INSTALLER.read_text(encoding="utf-8")
    parts = []
    for name in FUNCTIONS:
        match = re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", text, re.MULTILINE | re.DOTALL)
        assert match, name
        parts.append(match.group(0))
    return "".join(parts)


class AptSourcesDedupTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name)
        self.dir = base / "sources.list.d"
        self.dir.mkdir()
        self.list = base / "sources.list"
        self.list.write_text("# empty\n", encoding="utf-8")

    def write(self, name: str, text: str) -> Path:
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def bash(self, body: str) -> subprocess.CompletedProcess[str]:
        script = (
            "set -euo pipefail\n"
            # Act only inside the temp sources dir; /var/lib/aidycos writes are no-ops.
            'sudo() { [[ "$*" == *"$APT_SOURCES_DIR"* ]] || { [[ ! -p /dev/stdin ]] || cat >/dev/null; return 0; }\n'
            '  if [[ "$1" == tee ]]; then shift; tee "$@"; else "$@"; fi; }\n'
            f"APT_SOURCES_DIR={self.dir}\nAPT_SOURCES_LIST={self.list}\n"
            f"STANDARD_SOURCE={self.dir}/aidycos-debian.sources\n"
            f"BACKPORT_SOURCE={self.dir}/aidycos-backports.sources\n"
            f"{functions_source()}{body}\n"
        )
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)

    def test_https_system_source_makes_ours_redundant_and_it_is_pruned(self) -> None:
        ours = self.write("aidycos-debian.sources", AIDYCOS_DEBIAN)
        ours_bp = self.write("aidycos-backports.sources", AIDYCOS_BACKPORTS)
        system = self.write("debian.sources", SYSTEM_DEBIAN_HTTPS)
        # One-line .list format, with options in brackets, covers backports.
        self.list.write_text(
            "deb [signed-by=/usr/share/keyrings/debian-archive-keyring.gpg] "
            "https://deb.debian.org/debian/ trixie-backports main contrib non-free non-free-firmware\n",
            encoding="utf-8",
        )
        result = self.bash("prune_redundant_aidycos_sources")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(ours.exists())
        self.assertFalse(ours_bp.exists())
        self.assertTrue(system.exists())
        self.assertIn("Fuente APT duplicada quitada", result.stdout)

    def test_missing_component_keeps_ours(self) -> None:
        ours = self.write("aidycos-debian.sources", AIDYCOS_DEBIAN)
        self.write("debian.sources", SYSTEM_DEBIAN_HTTPS.replace(" non-free-firmware", ""))
        result = self.bash("prune_redundant_aidycos_sources")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(ours.exists())

    def test_disabled_system_source_does_not_count(self) -> None:
        ours = self.write("aidycos-debian.sources", AIDYCOS_DEBIAN)
        disabled = SYSTEM_DEBIAN_HTTPS.replace("Types: deb\n", "Types: deb\nEnabled: no\n")
        self.write("debian.sources", disabled)
        self.bash("prune_redundant_aidycos_sources")
        self.assertTrue(ours.exists())

    def test_only_one_suite_covered_keeps_ours(self) -> None:
        ours = self.write("aidycos-debian.sources", AIDYCOS_DEBIAN)
        self.write("debian.sources", SYSTEM_DEBIAN_HTTPS.replace("trixie trixie-updates", "trixie"))
        self.bash("prune_redundant_aidycos_sources")
        self.assertTrue(ours.exists())

    def test_ensure_source_does_not_duplicate_configured_archive(self) -> None:
        self.write("debian.sources", SYSTEM_DEBIAN_HTTPS)
        result = self.bash(f"ensure_source \"$STANDARD_SOURCE\" \"$(cat <<'X'\n{AIDYCOS_DEBIAN}X\n)\"")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse((self.dir / "aidycos-debian.sources").exists())
        self.assertIn("ya están configuradas", result.stdout)

    def test_ensure_source_creates_when_archive_is_absent(self) -> None:
        self.write("chatgpt.sources", "Types: deb\nURIs: https://example.invalid/deb\nSuites: stable\nComponents: main\n")
        result = self.bash(f"ensure_source \"$STANDARD_SOURCE\" \"$(cat <<'X'\n{AIDYCOS_DEBIAN}X\n)\"")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.dir / "aidycos-debian.sources").read_text(), AIDYCOS_DEBIAN)
        self.assertIn("Fuente APT de AidyCOS añadida", result.stdout)


if __name__ == "__main__":
    unittest.main()
