"""The profile reapply used by aidycos-update must skip work that already matches."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"
UPDATER = ROOT / "scripts" / "aidycos-update"
BOOT = ROOT / "packaging" / "boot" / "apply-aidycos-boot.sh"
NETWORK = ROOT / "packaging" / "network" / "apply-aidycos-network.sh"
HYPRBARS = ROOT / "packaging" / "hyprland" / "setup-hyprbars.sh"
CSD = ROOT / "packaging" / "hyprland" / "setup-csd-minimize.sh"


class UpdateFastPathTests(unittest.TestCase):
    def test_updater_timer_stays_quiet_when_current(self) -> None:
        text = UPDATER.read_text(encoding="utf-8")
        self.assertIn("INVOCATION_ID", text)
        self.assertLess(text.index("INVOCATION_ID"), text.index("Ya está actualizado"))

    def test_updater_retries_transient_github_timeouts(self) -> None:
        text = UPDATER.read_text(encoding="utf-8")
        # Both the metadata check and the archive download hit GitHub; a single
        # slow connect (curl 28) used to abort the whole update.
        self.assertEqual(text.count("--retry 3"), 2)
        self.assertIn("api.github.com", text)
        self.assertIn("codeload.github.com", text)

    def test_updater_asks_password_without_a_console(self) -> None:
        text = UPDATER.read_text(encoding="utf-8")
        self.assertIn("SUDO_ASKPASS", text)
        self.assertIn("zenity --password", text)
        self.assertIn("setsid bash", text)
        self.assertIn("segundo plano", text)
        self.assertNotIn("find_terminal", text)
        self.assertNotIn("hyprctl dispatch exec", text)
        self.assertNotIn("Pulsa Enter para cerrar", text)

    def test_updater_notices_jugoo_only_pushes(self) -> None:
        updater = UPDATER.read_text(encoding="utf-8")
        installer = INSTALLER.read_text(encoding="utf-8")
        # Same repo, branch override and stamp file the profile uses to deploy Jugoo.
        self.assertIn('JUGOO_REPO="aidycsolutions-ctrl/jugoo"', updater)
        self.assertIn("https://github.com/aidycsolutions-ctrl/jugoo.git", installer)
        self.assertIn("AIDYCOS_JUGOO_REF:-main", updater)
        self.assertIn("AIDYCOS_JUGOO_REF:-main", installer)
        self.assertIn("aidycos/jugoo-deploy-stamp", updater)
        self.assertIn("aidycos/jugoo-deploy-stamp", installer)
        # The installer stamps "<jugoo sha> <overlay hash>"; the updater reads field 1.
        self.assertIn('jugoo_stamp="${remote_sha} ${overlay_hash}"', installer)
        self.assertIn("git ls-remote --heads", updater)
        # "Up to date" only when neither AidyCOS nor Jugoo moved.
        self.assertLess(updater.index("jugoo_changed=1"), updater.index("AidyCOS está actualizado"))
        self.assertIn('"${aidycos_changed}" != 1 && "${jugoo_changed}" != 1', updater)
        self.assertIn("barra Jugoo disponible", updater)

    def test_update_question_accepts_enter_as_yes(self) -> None:
        text = UPDATER.read_text(encoding="utf-8")
        self.assertIn('dialog.set_buttons(["_No", "_Sí"])', text)
        self.assertLess(text.index('dialog.set_buttons(["_No", "_Sí"])'), text.index("dialog.set_default_button(1)"))
        self.assertIn("dialog.set_cancel_button(0)", text)
        self.assertLess(text.index("self.hold()"), text.index("dialog.choose"))
        self.assertIn("Pulsa Enter para actualizar", text)

    def test_finished_update_does_not_keep_the_lock(self) -> None:
        text = UPDATER.read_text(encoding="utf-8")
        self.assertIn("FD_CLOEXEC", text)
        self.assertIn("update_lock_is_live", text)
        self.assertLess(text.index("lock_fd_cloexec 9"), text.index("flock -n 9"))
        start = text.index("lock_fd_cloexec()")
        end = text.index("# end lock-helpers\n")
        helpers = text[start:end]
        script = (
            "set -euo pipefail\n"
            + helpers
            + """
LOCK="$(mktemp)"
python3 - "$LOCK" <<'PY' &
import fcntl, os, sys, time
fd = os.open(sys.argv[1], os.O_RDWR)
fcntl.flock(fd, fcntl.LOCK_EX)
time.sleep(30)
PY
holder=$!
sleep 0.2
if acquire_update_lock; then
  echo recovered
else
  echo blocked
fi
kill "$holder" 2>/dev/null || true
wait "$holder" 2>/dev/null || true
rm -f "$LOCK"
"""
        )
        import subprocess
        result = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("recovered", result.stdout)
        self.assertNotIn("blocked", result.stdout)

    def test_terminal_update_releases_the_lock_before_applying(self) -> None:
        # Holding fd 9 while running apply.sh inline made it see "another
        # update" (this very process) and quit silently without updating.
        text = UPDATER.read_text(encoding="utf-8")
        start = text.index('if [[ "${gui_apply}" != 1 ]]; then')
        block = text[start:text.index("fi\n", start)]
        self.assertLess(block.index("exec 9>&-"), block.index('bash "${apply_script}"'))
        self.assertIn("Ya hay una actualización de AidyCOS en curso", text)

    def test_installer_skips_repeated_apt_and_deploys(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn("PROFILE_REFRESH", text)
        self.assertIn("apt_install_missing", text)
        self.assertIn("sources_changed", text)
        self.assertIn("desktop_packages_present", text)
        self.assertIn("jugoo-deploy-stamp", text)
        self.assertIn("printers-stamp", text)
        self.assertIn("refresh_icon_cache", text)
        self.assertNotIn("gtk-update-icon-cache -f", text)

    def test_boot_skips_grub_and_initramfs_when_files_match(self) -> None:
        text = BOOT.read_text(encoding="utf-8")
        self.assertLess(
            text.index("if boot_already_current; then"),
            text.index('run_root "${UPDATE_GRUB}"'),
        )
        self.assertIn('"${UPDATE_INITRAMFS}"', text)

    def test_network_does_not_restart_when_profile_matches(self) -> None:
        text = NETWORK.read_text(encoding="utf-8")
        self.assertLess(
            text.index("if network_profile_current; then"),
            text.rindex("run_root systemctl restart NetworkManager.service"),
        )

    def test_update_restarts_running_bar_after_jugoo_deploy(self) -> None:
        # The bar keeps its imported modules: without a restart a deployed
        # Jugoo only showed up after Super+Shift+J or a new session.
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertLess(
            text.index('  python3 "${ROOT}/scripts/deploy-jugoo.py"'),
            text.index("  JUGOO_CHANGED=1\n  trap - RETURN"),
        )
        self.assertLess(text.index("\nreload_hypr_windows\n"), text.index("\nrestart_jugoo_shell\n"))
        self.assertLess(text.index("\ninstall_jugoo\n"), text.index("\nrestart_jugoo_shell\n"))

        start = text.index("restart_jugoo_shell() {")
        end = text.index("\n}\n", start) + 3
        function = text[start:end]

        def run(changed: str, owned: str) -> list[str]:
            with tempfile.TemporaryDirectory() as tmp:
                bin_dir = Path(tmp)
                calls = bin_dir / "calls"
                for name, body in (
                    ("systemctl", 'echo "systemctl $*" >>"$CALLS"'),
                    (
                        "gdbus",
                        'echo "gdbus $*" >>"$CALLS"\n'
                        'case "$*" in *NameHasOwner*) echo "($OWNED,)";; esac',
                    ),
                ):
                    tool = bin_dir / name
                    tool.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
                    tool.chmod(0o755)
                script = f"set -euo pipefail\n{function}\nJUGOO_CHANGED={changed}\nrestart_jugoo_shell\n"
                subprocess.run(
                    ["bash", "-c", script],
                    check=True,
                    capture_output=True,
                    env={**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "CALLS": str(calls), "OWNED": owned},
                )
                return calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []

        self.assertEqual(run("0", "true"), [])
        idle = run("1", "false")
        self.assertIn("systemctl --user try-restart jugoo-task-watcher.service", idle)
        self.assertFalse(any("Activate" in line for line in idle))
        running = run("1", "true")
        self.assertTrue(any("org.gtk.Actions.Activate restart" in line for line in running))

    def test_plugins_do_not_reload_when_already_built(self) -> None:
        for path in (HYPRBARS, CSD):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("ya compilado para", text)
            self.assertIn("plugin_loaded", text)


if __name__ == "__main__":
    unittest.main()
