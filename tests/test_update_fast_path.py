"""The profile reapply used by aidycos-update must skip work that already matches."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-debian-profile.sh"
LIB = ROOT / "scripts" / "lib-actualizar.sh"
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

    def lock_helpers(self) -> str:
        text = UPDATER.read_text(encoding="utf-8")
        return text[text.index("# lock-helpers\n"):text.index("# end lock-helpers\n")]

    def run_bash(self, body: str) -> subprocess.CompletedProcess:
        script = "set -euo pipefail\n" + self.lock_helpers() + body
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=30)

    def test_finished_update_does_not_keep_the_lock(self) -> None:
        # A daemon started by an older updater still holds the old inode.
        text = UPDATER.read_text(encoding="utf-8")
        self.assertIn("update_lock_is_live", text)
        result = self.run_bash("""
LOCK="$(mktemp)"
python3 - "$LOCK" <<'PY' &
import fcntl, os, sys, time
fd = os.open(sys.argv[1], os.O_RDWR)
fcntl.flock(fd, fcntl.LOCK_EX)
time.sleep(30)
PY
holder=$!
sleep 0.3
if acquire_update_lock; then echo recovered; else echo blocked; fi
kill "$holder" 2>/dev/null || true
wait "$holder" 2>/dev/null || true
rm -f "$LOCK"
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("recovered", result.stdout)

    def test_children_never_inherit_the_lock(self) -> None:
        # bash cannot mark fd 9 CLOEXEC, so the bar and the window daemon kept
        # the lock after an update. Now a holder process owns it.
        result = self.run_bash("""
LOCK="$(mktemp)"
acquire_update_lock
sleep 30 &
child=$!
other() { bash -c "$(declare -f lock_take); LOCK='$LOCK'; lock_take && echo free || echo busy"; }
echo "held:$(other)"
release_update_lock
echo "released:$(other)"
kill "$child"
bash -c "$(declare -f lock_take); LOCK='$LOCK'; lock_take; echo \\$LOCK_HOLDER_PID" >"$LOCK.pid"
sleep 1.2
kill -0 "$(cat "$LOCK.pid")" 2>/dev/null && echo "orphan:alive" || echo "orphan:gone"
rm -f "$LOCK" "$LOCK.pid"
""")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("held:busy", result.stdout)
        self.assertIn("released:free", result.stdout)
        self.assertIn("orphan:gone", result.stdout)

    def test_question_does_not_hold_the_lock(self) -> None:
        text = UPDATER.read_text(encoding="utf-8")
        self.assertLess(text.index("\nrelease_update_lock\n"), text.index('ask_update "${prompt}"'))
        # It closes by itself and a second one does not open on top.
        self.assertIn("AIDYCOS_ASK_TIMEOUT:-600", text)
        self.assertIn("app.get_is_remote()", text)
        self.assertIn("--timeout=", text)

    def test_timer_update_survives_the_end_of_its_service(self) -> None:
        # systemd killed the setsid apply.sh as soon as the oneshot service
        # that asked the question exited.
        text = UPDATER.read_text(encoding="utf-8")
        launch = text[text.index("release_update_lock\n# The daily timer"):]
        self.assertIn("systemd-run --user --scope", launch)
        self.assertLess(launch.index("systemd-run --user --scope"), launch.index("is-active --quiet"))
        self.assertLess(launch.index("is-active --quiet"), launch.index('notify_info "Actualizando'))

    def test_apply_script_gets_the_lock_helpers(self) -> None:
        text = UPDATER.read_text(encoding="utf-8")
        self.assertIn('updater.index("# lock-helpers\\n")', text)
        self.assertIn('if "acquire_update_lock()" not in text:', text)
        self.assertNotIn("exec 9", text)

    def test_terminal_update_releases_the_lock_before_applying(self) -> None:
        # Holding the lock while running apply.sh inline made it see "another
        # update" (this very process) and quit silently without updating.
        text = UPDATER.read_text(encoding="utf-8")
        start = text.index('if [[ "${gui_apply}" != 1 ]]; then')
        block = text[start:text.index("fi\n", start)]
        self.assertLess(block.index("release_update_lock"), block.index('bash "${apply_script}"'))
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
        functions = text[start:end]

        def run(changed: str, owned: str, comes_back: bool = True) -> list[str]:
            with tempfile.TemporaryDirectory() as tmp:
                bin_dir = Path(tmp)
                calls = bin_dir / "calls"
                home = bin_dir / "home"
                launcher = home / ".local" / "bin" / "jugoo"
                launcher.parent.mkdir(parents=True)
                launcher.write_text('#!/bin/sh\necho "launcher" >>"$CALLS"\n', encoding="utf-8")
                launcher.chmod(0o755)
                # «restart» uses execv and keeps the PID: what changes when the bar
                # comes back is its unique bus name.
                pid_body = (
                    'n=$(cat "$CALLS.n" 2>/dev/null || echo 0); echo $((n+1)) >"$CALLS.n"; '
                    'if [ "$n" -eq 0 ] || [ "$BACK" != 1 ]; then echo "(\':1.10\',)"; '
                    'else echo "(\':1.20\',)"; fi'
                )
                for name, body in (
                    ("systemctl", 'echo "systemctl $*" >>"$CALLS"'),
                    (
                        "gdbus",
                        'echo "gdbus $*" >>"$CALLS"\n'
                        'case "$*" in *NameHasOwner*) echo "($OWNED,)";; '
                        f'*GetNameOwner*) {pid_body};; esac',
                    ),
                ):
                    tool = bin_dir / name
                    tool.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
                    tool.chmod(0o755)
                script = (
                    f"set -euo pipefail\nsource '{LIB}'\n"
                    f"aidycos_pide() {{ echo \"pide $*\" >>\"$CALLS\"; }}\n{functions}\n"
                    f"JUGOO_CHANGED={changed}\nrestart_jugoo_shell\nsleep 0.5\n"
                )
                env = {
                    key: value for key, value in os.environ.items()
                    if key not in ("HYPRLAND_INSTANCE_SIGNATURE", "WAYLAND_DISPLAY")
                }
                env.update({
                    "PATH": f"{bin_dir}:{os.environ['PATH']}", "CALLS": str(calls), "OWNED": owned,
                    "BACK": "1" if comes_back else "0", "HOME": str(home), "JUGOO_RESTART_WAIT": "2",
                })
                subprocess.run(["bash", "-c", script], check=True, capture_output=True, env=env)
                return calls.read_text(encoding="utf-8").splitlines() if calls.exists() else []

        self.assertEqual(run("0", "true"), [])
        idle = run("1", "false")
        self.assertIn("systemctl --user try-restart jugoo-task-watcher.service", idle)
        self.assertFalse(any("Activate" in line for line in idle))
        running = run("1", "true")
        self.assertTrue(any("org.gtk.Actions.Activate restart" in line for line in running))
        self.assertNotIn("launcher", running)
        # The new bar never showed up: start it, and ask for a new session.
        lost = run("1", "true", comes_back=False)
        self.assertIn("launcher", lost)
        self.assertTrue(any(line.startswith("pide sesion") for line in lost))

    def test_plugins_never_recompile_during_an_update_without_need(self) -> None:
        # g++ on every update froze PCs with little RAM.
        for path in (HYPRBARS, CSD):
            text = path.read_text(encoding="utf-8")
            loaded_branch = text[text.index("no cargó en esta sesión"):]
            self.assertIn('if [[ -n "${AIDYCOS_PREPARADO:-}" ]]; then', text)
            self.assertIn("MemAvailable", text)
            self.assertIn("nice -n 19 ionice -c 3 g++", text)
            self.assertLess(text.index("MemAvailable"), text.index("nice -n 19 ionice -c 3 g++"))
            self.assertIn("se cargará al volver a entrar", text)

    def test_plugin_failure_does_not_abort_the_update(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        block = text[text.index("plugin_warning() {"):text.index("# GNOME/IBus default Super+Space")]
        self.assertNotIn("exit 1", block)
        self.assertIn('aidycos_pide sesion', block)

    def test_old_root_launchers_are_removed(self) -> None:
        text = INSTALLER.read_text(encoding="utf-8")
        self.assertIn("for stale in /usr/local/bin/jugoo /usr/local/bin/aidycos-update; do", text)
        self.assertIn("JUGOO_BUS_NAME=com.jugoo.Shell", text)
        lua = (ROOT / "packaging" / "hyprland" / "aidycos.lua").read_text(encoding="utf-8")
        self.assertIn('local JUGOO = HOME .. "/.local/bin/jugoo"', lua)
        self.assertIn('exec(HOME .. "/.local/bin/aidycos-update --check")', lua)
        self.assertNotIn('exec("jugoo action', lua)

    def test_plugins_do_not_reload_when_already_built(self) -> None:
        for path in (HYPRBARS, CSD):
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("ya compilado para", text)
            self.assertIn("plugin_loaded", text)


if __name__ == "__main__":
    unittest.main()
