"""Thunar se quita sin arrastrar otros escritorios ni perder las USB."""

import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = (ROOT / "scripts/install-debian-profile.sh").read_text(encoding="utf-8")
FUNCTION = re.search(r"^retirar_thunar\(\) \{\n.*?^\}\n", INSTALLER, re.M | re.S).group(0)


class RemoveThunarTests(unittest.TestCase):
    def _run(self, installed: str, simulated: str, simulate_ok: bool = True) -> tuple[str, str]:
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "log"
            log.touch()
            script = f"""set -euo pipefail
unset WAYLAND_DISPLAY
sudo() {{ echo "$*" >>'{log}'; }}
dpkg-query() {{ printf '{installed}'; }}
apt-get() {{ printf '{simulated}'; {'true' if simulate_ok else 'return 100'}; }}
{FUNCTION.replace('/usr/bin/thunar --quit', 'true')}
retirar_thunar
echo fin
"""
            result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, check=True)
            self.assertTrue(result.stdout.endswith("fin\n"))
            return result.stdout, log.read_text()

    def test_removed_with_its_plugins(self) -> None:
        _out, log = self._run(
            "installed thunar\\ninstalled thunar-volman\\nconfig-files thunar-data\\n",
            "Remv thunar [4.20]\\nRemv thunar-volman [4.20]\\n",
        )
        self.assertIn("apt-get remove -y thunar thunar-volman\n", log)

    def test_kept_when_another_desktop_needs_it(self) -> None:
        out, log = self._run("installed thunar\\n", "Remv xfce4 [4.20]\\nRemv thunar [4.20]\\n")
        self.assertNotIn("remove -y", log)
        self.assertIn("xfce4", out)

    def test_kept_when_apt_cannot_tell(self) -> None:
        _out, log = self._run("installed thunar\\n", "", simulate_ok=False)
        self.assertNotIn("remove -y", log)

    def test_nothing_to_do_without_thunar(self) -> None:
        _out, log = self._run("", "")
        self.assertNotIn("remove -y", log)

    def test_session_starts_the_replacement(self) -> None:
        lua = (ROOT / "packaging/hyprland/aidycos.lua").read_text(encoding="utf-8")
        self.assertIn('hl.exec_cmd("/usr/local/bin/aidycos-archivos")', lua)
        self.assertNotIn("thunar", lua)
        self.assertIn("/usr/local/bin/aidycos-archivos", INSTALLER)
        self.assertLess(INSTALLER.index("\ninstall_aidycexplorer\n"), INSTALLER.index("\nretirar_thunar\n"))


if __name__ == "__main__":
    unittest.main()
