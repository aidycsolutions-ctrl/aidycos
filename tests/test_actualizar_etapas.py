"""Updates download everything first and only then apply it."""

from __future__ import annotations

import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"
PREPARE = ROOT / "scripts" / "preparar-actualizacion.sh"
LIB = ROOT / "scripts" / "lib-actualizar.sh"
UPDATER = ROOT / "scripts" / "aidycos-update"
BOOT = ROOT / "packaging" / "boot" / "apply-aidycos-boot.sh"
SHA = "a" * 40


def script(path: Path, body: str) -> None:
    path.write_text("#!/bin/bash\n" + body, encoding="utf-8")
    path.chmod(0o755)


def bash(code: str, env: dict[str, str], **kwargs) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", "-c", "set -euo pipefail\n" + code], env=env,
                          capture_output=True, text=True, timeout=60, **kwargs)


class DownloadListTests(unittest.TestCase):
    def test_every_package_the_installer_asks_for_is_downloaded_first(self) -> None:
        # Only the modules the download stage follows, not every module.
        known, pending = set(), ["aidyc-desktop"]
        while pending:
            module = ROOT / "aidycos" / "modules" / pending.pop() / "module.toml"
            data = tomllib.loads(module.read_text(encoding="utf-8"))
            known.update(data.get("packages", {}).get("apt", []))
            pending += data.get("depends_on", [])
        out = bash(f"source '{LIB}'; printf '%s\\n' \"${{AIDYCOS_APT_PERFIL[@]}}\" \"${{AIDYCOS_APT_BACKPORTS[@]}}\"",
                   dict(os.environ))
        known.update(out.stdout.split())

        asked: set[str] = set()
        text = INSTALLER.read_text(encoding="utf-8")
        text = text[text.index("PROFILE_REFRESH=0\n"):].replace("\\\n", " ")
        for match in re.finditer(r"(?:apt_install_missing|apt-get install)\s+([^\n;|&>]+)", text):
            words = match.group(1).split()
            asked.update(w for w in words if re.fullmatch(r"[a-z0-9][a-z0-9.+-]+", w))
        asked.discard("trixie-backports")
        # Loops that check dpkg one by one: for pkg in a b c; do … dpkg-query/pkg_installed
        for match in re.finditer(r"for (\w*pkg) in ([a-z0-9][^;$]*); do", text):
            asked.update(match.group(2).split())
        for name in ("setup-hyprbars.sh", "setup-csd-minimize.sh"):
            source = (ROOT / "packaging" / "hyprland" / name).read_text(encoding="utf-8")
            asked.update(re.search(r"^PACKAGES=\((.*)\)$", source, re.M).group(1).split())
        self.assertGreater(len(asked), 25)
        # mate-polkit: only a fallback when Hyprland's own agent does not exist.
        self.assertEqual(asked - known - {"mate-polkit"}, set())


class ShimTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "log"
        self.log.touch()
        script(self.bin / "sudo", f'echo "sudo $*" >>"{self.log}"\n')
        script(self.bin / "systemctl", f'echo "systemctl $*" >>"{self.log}"\n')
        script(self.bin / "apt-cache", f'echo "apt-cache $*" >>"{self.log}"\n')
        script(self.bin / "dpkg-query", '[[ "${@: -1}" == ya-* ]] && echo installed || exit 1\n')

    def run_shims(self, code: str, **extra: str) -> list[str]:
        env = {"PATH": f"{self.bin}:{os.environ['PATH']}", "HOME": str(self.root), **extra}
        result = bash(f"source '{LIB}'; aidycos_shims '{self.root}/shims'; PATH='{self.root}/shims':$PATH\n{code}", env)
        self.assertEqual(result.returncode, 0, result.stderr)
        return self.log.read_text(encoding="utf-8").splitlines()

    def test_installed_packages_are_neither_refreshed_nor_upgraded(self) -> None:
        calls = self.run_shims("sudo apt-get update; sudo apt-get install -y ya-hyprland ya-qt; apt-cache show ya-qt")
        self.assertEqual(calls, [])

    def test_only_missing_packages_are_installed(self) -> None:
        calls = self.run_shims("sudo apt-get install -y ya-qt nuevo; sudo systemctl enable --now x.service",
                               AIDYCOS_PREPARADO="/x")
        self.assertEqual(calls, ["sudo apt-get install -y --no-install-recommends nuevo",
                                 "sudo systemctl enable --now x.service"])

    def test_one_conflict_does_not_leave_the_bar_without_its_packages(self) -> None:
        script(self.bin / "sudo", f'''echo "sudo $*" >>"{self.log}"
[[ "$*" == *choca* && "$*" != *trixie-backports* ]] && exit 100
exit 0
''')
        calls = self.run_shims("sudo apt-get install -y python3-gi choca")
        self.assertEqual(calls, ["sudo apt-get install -y python3-gi choca",
                                 "sudo apt-get install -y python3-gi",
                                 "sudo apt-get install -y choca",
                                 "sudo apt-get install -y -t trixie-backports choca"])

    def test_bar_packages_are_repaired_one_by_one(self) -> None:
        script(self.bin / "dpkg-query", '[[ "${@: -1}" == *qtquick ]] && exit 1\necho installed\n')
        self.run_shims("PATH=${PATH#*:}; aidycos_reparar_barra || true")
        calls = self.log.read_text(encoding="utf-8").splitlines()
        self.assertEqual(calls, [f"sudo apt-get install -y --no-install-recommends {name}"
                                 for name in ("python3-pyqt6.qtquick", "qml6-module-qtquick")])

    def test_list_mode_changes_nothing(self) -> None:
        listing = self.root / "lista"
        calls = self.run_shims("sudo apt-get install -y ya-qt nuevo; sudo systemctl enable --now x.service;"
                               "systemctl --user enable --now y.service", AIDYCOS_APT_LISTA=str(listing))
        self.assertEqual(calls, [])
        self.assertEqual(listing.read_text(encoding="utf-8"), "nuevo\n")


@unittest.skipUnless(shutil.which("git"), "git no instalado")
class LocalCopiesTests(unittest.TestCase):
    def test_git_reads_the_downloaded_copy_and_keeps_the_real_url(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "src"
            env = {**os.environ, "HOME": temp, "GIT_CONFIG_NOSYSTEM": "1", "GIT_ALLOW_PROTOCOL": "file",
                   "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                   "GIT_COMMITTER_EMAIL": "t@t"}
            result = bash(f"""
git init -q -b main '{source}'
echo uno >'{source}/a'; git -C '{source}' add a; git -C '{source}' commit -qm uno
mkdir -p '{root}/cache/repos'
for r in jugoo hyprConfig; do git clone -q --bare '{source}' "{root}/cache/repos/$r.git"; done
source '{LIB}'
aidycos_usar_copias '{root}/cache'
git ls-remote --heads https://github.com/aidycsolutions-ctrl/jugoo.git refs/heads/main | grep -q main
git clone -q --depth 1 --branch main https://github.com/aidycsolutions-ctrl/jugoo.git '{root}/jugoo'
git clone -q https://github.com/CarlosJGO/hyprConfig.git '{root}/hypr'
git -C '{root}/hypr' remote set-url origin git@github.com:CarlosJGO/hyprConfig.git
git -C '{root}/hypr' fetch -q origin main
git -C '{root}/jugoo' config remote.origin.url
""", env)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.strip(), "https://github.com/aidycsolutions-ctrl/jugoo.git")


class InstallerStagesTests(unittest.TestCase):
    def test_nothing_is_applied_before_the_download_finishes(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        prepare = text.index("scripts/preparar-actualizacion.sh")
        for step in ("sources_changed=0", '"${ROOT}/scripts/install-local.sh"', "\ninstall_jugoo\n",
                     "scripts/apply-hypr-config.py"):
            self.assertLess(prepare, text.index(step), step)
        self.assertLess(prepare, text.index("aidycos_usar_copias"))

    def test_light_steps(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn("nice -n 19 ionice -c 3", text)
        self.assertIn("renice -n 10", text)
        # A bare trigger replays every device of the machine.
        self.assertNotRegex(text, r"udevadm trigger\s*(;|$)")
        boot = BOOT.read_text(encoding="utf-8")
        self.assertIn('"${rebuild_initramfs}" == 1', boot)
        self.assertLess(boot.index("rebuild_initramfs=1"), boot.index('run_root install -d -m 0755 "${PLYMOUTH_THEME_DIR}"'))


class UpdaterFlowTests(unittest.TestCase):
    """Runs aidycos-update with GitHub, dialogs and the installer replaced."""

    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "log"
        self.log.touch()
        self.tar = self.root / "src.tar.gz"
        real_python = shutil.which("python3")
        script(self.bin / "python3", f'[[ "$*" == *"import gi"* ]] && exit 1\nexec {real_python} "$@"\n')
        script(self.bin / "curl", f'''
out=""; prev=""
for a in "$@"; do [[ "$prev" == -o ]] && out="$a"; prev="$a"; done
if [[ "$*" == *api.github.com* ]]; then
  echo '{{"sha":"{SHA}","commit":{{"message":"nuevo","committer":{{"date":"2026-01-01T00:00:00Z"}}}}}}'
elif [[ "$*" == *releases/latest* ]]; then
  exit 22
else
  echo "descarga" >>"{self.log}"
  [[ -f "{self.tar}" ]] || exit 22
  cp "{self.tar}" "$out"
fi
''')
        script(self.bin / "git", "exit 1\n")
        script(self.bin / "sudo", "exit 0\n")
        script(self.bin / "systemctl", f'echo "systemctl $*" >>"{self.log}"\n')
        script(self.bin / "notify-send", f'echo "aviso: ${{@: -1}}" >>"{self.log}"\n')
        script(self.bin / "zenity", f'''
echo "zenity $1 ${{*//$'\\n'/ }}" >>"{self.log}"
[[ "$*" == *--default-cancel* ]] && exit "${{FAKE_REBOOT:-1}}"
exit 0
''')

    def package(self, body: str) -> None:
        data = ("#!/bin/bash\n" + body).encode()
        with tarfile.open(self.tar, "w:gz") as tar:
            info = tarfile.TarInfo(f"aidycos-{SHA}/scripts/install-debian-profile.sh")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))

    def update(self, last: str, **extra: str) -> list[str]:
        env = {key: value for key, value in os.environ.items() if not key.startswith(("XDG_", "AIDYCOS_"))}
        env.update(HOME=str(self.root / "home"), PATH=f"{self.bin}:{os.environ['PATH']}", DISPLAY=":9",
                   WAYLAND_DISPLAY="x", XDG_RUNTIME_DIR=str(self.root / "run"), FAKE_LOG=str(self.log), **extra)
        (self.root / "home").mkdir(exist_ok=True)
        result = subprocess.run(["bash", str(UPDATER)], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        # The work goes on in the background: wait for its last message.
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline:
            lines = self.log.read_text(encoding="utf-8").splitlines()
            if any(last in line for line in lines):
                return lines
            time.sleep(0.05)
        self.fail("\n".join(self.log.read_text(encoding="utf-8").splitlines()))

    INSTALLER_BODY = '''
echo "instalador $* preparado=${AIDYCOS_PREPARADO:-no}" >>"$FAKE_LOG"
cat "$XDG_RUNTIME_DIR"/jugoo/progreso/*.json >>"$FAKE_LOG"
mkdir -p "$HOME/.local/share/aidycos"
printf "%b" "$FAKE_PIDE" >"$HOME/.local/share/aidycos/update-pide"
'''

    def test_downloads_then_applies_then_says_no_restart(self) -> None:
        self.package(self.INSTALLER_BODY)
        lines = self.update("Actualización lista", FAKE_PIDE="")
        cache = self.root / "home/.cache/aidycos/actualizacion"
        steps = [next(i for i, line in enumerate(lines) if text in line) for text in (
            "aviso: Descargando", "descarga", "instalador --preparar preparado=no", "Descargando AidyCOS",
            "aviso: Todo descargado. Aplicando", f"instalador --no-reboot preparado={cache}", "Aplicando AidyCOS",
            "No hace falta reiniciar")]
        steps[1] = lines.index("descarga")
        self.assertEqual(steps, sorted(steps), lines)
        progress = [json.loads(line) for line in lines if line.startswith("{")]
        self.assertEqual(progress, [{"titulo": "Descargando AidyCOS", "progreso": 0.05},
                                    {"titulo": "Aplicando AidyCOS", "progreso": None}])
        self.assertEqual((self.root / "home/.local/share/aidycos/github-commit").read_text().strip(), SHA)

    def test_failed_download_applies_nothing(self) -> None:
        lines = self.update("zenity --error")
        self.assertTrue(any("No se cambió nada en el equipo" in line for line in lines), lines)
        self.assertFalse(any("instalador" in line for line in lines))

    def test_failed_preparation_applies_nothing(self) -> None:
        self.package('echo "instalador $*" >>"$FAKE_LOG"\n[[ "$1" != --preparar ]]\n')
        lines = self.update("zenity --error")
        self.assertEqual([line for line in lines if line.startswith("instalador")], ["instalador --preparar"])
        self.assertFalse((self.root / "home/.local/share/aidycos/github-commit").exists())

    def test_restart_is_offered_and_never_forced(self) -> None:
        self.package(self.INSTALLER_BODY)
        pide = "sesion\tpermiso X\nreiniciar\tnueva pantalla de arranque\nreiniciar\tnueva pantalla de arranque\n"
        lines = self.update("Reiniciar ahora", FAKE_PIDE=pide)
        self.assertTrue(any("reiniciar el equipo: nueva pantalla de arranque." in line for line in lines), lines)
        self.assertFalse(any("systemctl reboot" in line for line in lines))

    def test_restart_happens_when_accepted(self) -> None:
        self.package(self.INSTALLER_BODY)
        self.update("systemctl reboot", FAKE_PIDE="reiniciar\tx\n", FAKE_REBOOT="0")

    def test_logout_is_announced(self) -> None:
        self.package(self.INSTALLER_BODY)
        lines = self.update("Actualización lista", FAKE_PIDE="sesion\tpermiso para Bluetooth\n")
        self.assertTrue(any("Cierra sesión" in line and "Bluetooth" in line for line in lines), lines)


if __name__ == "__main__":
    unittest.main()
