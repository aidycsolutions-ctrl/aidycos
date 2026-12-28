"""AidyCOS on Carlos' Lua hyprConfig: dispatch translation, CSD rules, keyboard."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "packaging" / "hyprland" / "scripts"
sys.path.insert(0, str(SCRIPTS))

import decoraciones  # noqa: E402
import hypr_lua  # noqa: E402

_spec = importlib.util.spec_from_file_location("apply_hypr_config", ROOT / "scripts" / "apply-hypr-config.py")
apply_hypr_config = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(apply_hypr_config)

A = "address:0xabc"


class ToLuaTests(unittest.TestCase):
    def test_window_commands(self) -> None:
        self.assertEqual(hypr_lua.to_lua(f"focuswindow {A}"), 'hl.dsp.focus({ window = "address:0xabc" })')
        self.assertEqual(hypr_lua.to_lua(f"closewindow {A}"), 'hl.dsp.window.close({ window = "address:0xabc" })')
        self.assertEqual(
            hypr_lua.to_lua(f"movewindowpixel exact 10 -20,{A}"),
            'hl.dsp.window.move({ window = "address:0xabc", x = 10, y = -20, relative = false })',
        )
        self.assertEqual(
            hypr_lua.to_lua(f"resizewindowpixel exact 300 200,{A}"),
            'hl.dsp.window.resize({ window = "address:0xabc", x = 300, y = 200, relative = false })',
        )
        self.assertEqual(
            hypr_lua.to_lua(f"alterzorder top,{A}"),
            'hl.dsp.window.alter_zorder({ window = "address:0xabc", mode = "top" })',
        )
        self.assertEqual(
            hypr_lua.to_lua(f"fullscreenstate 0 0,{A}"),
            'hl.dsp.window.fullscreen_state({ internal = 0, client = 0, window = "address:0xabc" })',
        )
        self.assertEqual(hypr_lua.to_lua("fullscreenstate 3 3"), "hl.dsp.window.fullscreen_state({ internal = 3, client = 3 })")
        self.assertEqual(hypr_lua.to_lua("bringactivetotop"), "hl.dsp.window.bring_to_top()")

    def test_workspaces(self) -> None:
        self.assertEqual(hypr_lua.to_lua("workspace 3"), "hl.dsp.focus({ workspace = 3 })")
        self.assertEqual(hypr_lua.to_lua("workspace name:juegos"), 'hl.dsp.focus({ workspace = "name:juegos" })')
        self.assertEqual(
            hypr_lua.to_lua(f"movetoworkspacesilent special:minimizados,{A}"),
            'hl.dsp.window.move({ workspace = "special:minimizados", follow = false, window = "address:0xabc" })',
        )
        self.assertEqual(
            hypr_lua.to_lua("togglespecialworkspace minimizados"),
            'hl.dsp.workspace.toggle_special("minimizados")',
        )

    def test_exec(self) -> None:
        self.assertEqual(hypr_lua.to_lua("exec /usr/local/bin/aidyc"), 'hl.dsp.exec_cmd("/usr/local/bin/aidyc")')

    def test_unknown_command_is_an_error(self) -> None:
        with self.assertRaises(ValueError):
            hypr_lua.to_lua("killactive")

    def test_config_kind_follows_hyprland_lua(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = {"XDG_CONFIG_HOME": tmp, "JUGOO_HYPR_CONFIG": ""}
            with unittest.mock.patch.dict("os.environ", env):
                self.assertFalse(hypr_lua.config_is_lua())
                (Path(tmp) / "hypr").mkdir()
                (Path(tmp) / "hypr" / "hyprland.lua").write_text("", encoding="utf-8")
                self.assertTrue(hypr_lua.config_is_lua())


class CsdRulesTests(unittest.TestCase):
    def test_rules_are_a_lua_list_and_round_trip(self) -> None:
        rendered = decoraciones.render_csd_rules(["google-chrome", "org.gnome.Nautilus", "com.jugoo.Shell"])
        self.assertIn("return {", rendered)
        self.assertNotIn("com.jugoo.Shell", rendered)
        self.assertEqual(decoraciones.classes_in_rules(rendered), {"google-chrome", "org.gnome.Nautilus"})

    @unittest.skipUnless(shutil.which("lua"), "lua no instalado")
    def test_rules_load_in_lua(self) -> None:
        rendered = decoraciones.render_csd_rules(["google-chrome"])
        with tempfile.NamedTemporaryFile("w", suffix=".lua", delete=False) as stream:
            stream.write(rendered)
        out = subprocess.run(["lua", "-e", f'for _, c in ipairs(dofile("{stream.name}")) do print(c) end'],
                             capture_output=True, text=True, check=True).stdout
        self.assertEqual(out.strip(), r"^(google\-chrome)$")


class KeyboardTests(unittest.TestCase):
    def test_layout_from_classic_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            hypr = Path(tmp)
            (hypr / "hyprland.conf").write_text("input {\n    kb_layout = es\n    kb_variant = \n}\n", encoding="utf-8")
            self.assertEqual(apply_hypr_config.layout_from_classic(hypr), ("es", ""))
            (hypr / "aidycos.conf").write_text("input {\n    kb_layout = latam\n    kb_variant = deadtilde\n}\n",
                                               encoding="utf-8")
            self.assertEqual(apply_hypr_config.layout_from_classic(hypr), ("latam", "deadtilde"))

    def test_no_layout_without_classic_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(apply_hypr_config.layout_from_classic(Path(tmp)))


@unittest.skipUnless(shutil.which("git"), "git no instalado")
class CompatTests(unittest.TestCase):
    """hyprConfig on Hyprland 0.55: optional modules, hyprfocus and hypridle."""

    def _git(self, cwd: Path, *args: str) -> None:
        subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", "-C", str(cwd), *args],
                       check=True, capture_output=True)

    def test_update_keeps_jugoo_hypridle_and_reapplies_compat(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            upstream = root / "upstream"
            (upstream / "config").mkdir(parents=True)
            self._git(upstream, "init", "-q", "-b", "main")
            (upstream / "config" / "hyprfocus.lua").write_text(
                "for _, plugin in ipairs(hl.get_loaded_plugins() or {}) do end\n"
                'hl.exec_cmd("hyprpm reload -n")\n', encoding="utf-8")
            (upstream / "hypridle.conf").write_text(
                "lock_cmd = /home/carlosjgo/.local/bin/jugoo --hyprlock\n", encoding="utf-8")
            self._git(upstream, "add", ".")
            self._git(upstream, "commit", "-q", "-m", "uno")
            hypr = root / "home" / ".config" / "hypr"
            subprocess.run(["git", "clone", "-q", str(upstream), str(hypr)], check=True)

            with unittest.mock.patch.multiple(apply_hypr_config, HYPR_DIR=hypr, HOME=root / "home",
                                              HYPR_REF="main", DRY_RUN=False):
                apply_hypr_config.apply_compat()
                idle = (hypr / "hypridle.conf").read_text(encoding="utf-8")
                self.assertIn(str(root / "home" / ".local" / "bin" / "jugoo"), idle)
                self.assertNotIn("carlosjgo", idle)
                self.assertIn("hl.get_loaded_plugins and", (hypr / "config" / "hyprfocus.lua").read_text())
                # Hyprland shows an error for each missing one, even under pcall.
                for name in ("local", "local_variables", "jugoo_atajos", "jugoo_monitores", "jugoo_juegos",
                             "jugoo_theme_generated"):
                    self.assertTrue((hypr / "config" / f"{name}.lua").is_file(), name)
                self.assertIn("apply", (hypr / "config" / "jugoo_theme_generated.lua").read_text())
                # Without hyprpm's cache folder, «sudo mkdir» waited for a password nobody saw.
                self.assertIn('hl.exec_cmd("[ ! -d /var/cache/hyprpm/$USER ] || hyprpm reload -n")',
                              (hypr / "config" / "hyprfocus.lua").read_text())

                # Jugoo rewrites hypridle.conf; upstream moves on.
                (hypr / "hypridle.conf").write_text("lock_cmd = mio\n", encoding="utf-8")
                (hypr / "config" / "local.lua").write_text("-- mío\n", encoding="utf-8")
                (upstream / "nuevo.lua").write_text("-- dos\n", encoding="utf-8")
                self._git(upstream, "add", ".")
                self._git(upstream, "commit", "-q", "-m", "dos")

                apply_hypr_config.update_checkout()
                apply_hypr_config.apply_compat()

            self.assertTrue((hypr / "nuevo.lua").is_file())
            self.assertEqual((hypr / "hypridle.conf").read_text(encoding="utf-8"), "lock_cmd = mio\n")
            self.assertEqual((hypr / "config" / "local.lua").read_text(encoding="utf-8"), "-- mío\n")
            self.assertIn("hl.get_loaded_plugins and", (hypr / "config" / "hyprfocus.lua").read_text())
            self.assertEqual((hypr / "config" / "hyprfocus.lua").read_text().count("hyprpm reload -n"), 1)
            # Neither the compat patch nor Jugoo's hypridle count as local changes.
            self.assertEqual(list((root / "home" / ".config").glob("hypr.aidycos-cambios-*")), [])

    def test_compat_lets_jugoo_write_its_own_files_first(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config_home = root / ".config"
            hypr = config_home / "hypr"
            (hypr / "config").mkdir(parents=True)
            jugoo = root / "jugoo"
            (jugoo / "shell").mkdir(parents=True)
            (jugoo / "shell" / "__init__.py").write_text("", encoding="utf-8")
            # Stand-in for the fork's module: writes the real value, not the placeholder.
            (jugoo / "shell" / "autorreparar.py").write_text(
                "import os, pathlib\n"
                "def reparar_hypr(recargar=True):\n"
                "    assert recargar is False\n"
                "    path = pathlib.Path(os.environ['XDG_CONFIG_HOME']) / 'hypr/config/jugoo_juegos.lua'\n"
                "    path.write_text('return { enabled = false }\\n')\n",
                encoding="utf-8")
            (config_home / "aidycos").mkdir()
            (config_home / "aidycos" / "jugoo-source").write_text(f"{jugoo}\n", encoding="utf-8")
            with unittest.mock.patch.multiple(apply_hypr_config, HYPR_DIR=hypr, HOME=root,
                                              CONFIG_HOME=config_home, DRY_RUN=False):
                apply_hypr_config.apply_compat()
            self.assertEqual((hypr / "config" / "jugoo_juegos.lua").read_text(), "return { enabled = false }\n")
            self.assertTrue((hypr / "config" / "jugoo_monitores.lua").is_file())

    def test_checkout_is_recognized_while_git_reads_the_download_cache(self) -> None:
        # Actualizar redirige git a la caché con insteadOf; si el checkout no se
        # reconoce, cada actualización lo aparta como copia y clona otra vez.
        with tempfile.TemporaryDirectory() as tmp:
            hypr = Path(tmp) / "hypr"
            subprocess.run(["git", "init", "-q", str(hypr)], check=True)
            subprocess.run(["git", "-C", str(hypr), "remote", "add", "origin", apply_hypr_config.HYPR_REPO], check=True)
            redirect = {
                "GIT_CONFIG_COUNT": "1",
                "GIT_CONFIG_KEY_0": f"url.file://{tmp}/repos/hyprConfig.insteadOf",
                "GIT_CONFIG_VALUE_0": apply_hypr_config.HYPR_REPO.removesuffix(".git"),
            }
            with unittest.mock.patch.object(apply_hypr_config, "HYPR_DIR", hypr), \
                 unittest.mock.patch.dict("os.environ", redirect):
                self.assertTrue(apply_hypr_config.is_hyprconfig_checkout())

    def test_symlinked_config_becomes_a_real_folder(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            checkout = root / "proyectos" / "hyprConfig"
            (checkout / "config").mkdir(parents=True)
            self._git(checkout, "init", "-q", "-b", "main")
            (checkout / "config" / "local.lua").write_text("-- mío\n", encoding="utf-8")
            hypr = root / ".config" / "hypr"
            hypr.parent.mkdir()
            hypr.symlink_to(checkout)
            with unittest.mock.patch.multiple(apply_hypr_config, HYPR_DIR=hypr, DRY_RUN=False):
                apply_hypr_config.materialize_symlink()
                self.assertFalse(hypr.is_symlink())
                self.assertEqual((hypr / "config" / "local.lua").read_text(encoding="utf-8"), "-- mío\n")
                self.assertTrue((hypr / ".git").is_dir())
                self.assertTrue((checkout / "config" / "local.lua").is_file())
                # A dangling link only gets out of the way of the clone.
                shutil.rmtree(hypr)
                hypr.symlink_to(root / "no-existe")
                apply_hypr_config.materialize_symlink()
                self.assertFalse(hypr.is_symlink())

    def test_layer_survives_hyprland_without_get_loaded_plugins(self) -> None:
        text = (ROOT / "packaging" / "hyprland" / "aidycos.lua").read_text(encoding="utf-8")
        self.assertIn("if hl.get_loaded_plugins then", text)
        self.assertEqual(text.count("hl.get_loaded_plugins()"), 1)
        # Lua spells plugin names with «_»: «csd-minimize» is an unknown config key.
        self.assertIn("csd_minimize = {", text)
        self.assertNotIn('["csd-minimize"] = {', text)


class SpecialEventTests(unittest.TestCase):
    """Hyprland 0.55 shows a config error for an event it does not know, even in a pcall."""

    LINE = 'pcall(hl.on, "workspace.special_active", function(workspace) end)\n'

    def patched(self) -> str:
        text = self.LINE
        # Twice: a second pass must not patch what is already patched.
        for _ in range(2):
            for old, new in apply_hypr_config.COMPAT_PATCHES["config/jugoo_windowrules.lua"]:
                text = text.replace(old, new)
        return text

    @unittest.skipUnless(shutil.which("lua5.4") or shutil.which("lua"), "lua no instalado")
    def test_event_is_only_asked_for_where_it_exists(self) -> None:
        lua = shutil.which("lua5.4") or shutil.which("lua")
        for version, calls in (("0.55.2", "0"), ("0.55.4", "0"), ("0.56.0", "1"), ("0.57.2", "1")):
            script = (
                f'local n = 0; hl = {{ version = function() return "{version}" end, on = function() n = n + 1 end }}\n'
                + self.patched() + "io.write(n)"
            )
            done = subprocess.run([lua, "-e", script], capture_output=True, text=True, check=True)
            self.assertEqual(done.stdout, calls, version)


class OptionalModuleTests(unittest.TestCase):
    def test_game_module_keeps_the_game_features_on(self) -> None:
        # jugoo_gaming.lua turns them off only with «enabled = false».
        text = apply_hypr_config.OPTIONAL_MODULES["config/jugoo_juegos.lua"]
        body = " ".join(line for line in text.splitlines() if not line.startswith("--"))
        self.assertTrue(body.startswith("return {"), body)
        self.assertNotIn("false", body)

    @unittest.skipUnless(shutil.which("lua5.4") or shutil.which("lua"), "lua no instalado")
    def test_game_module_matches_what_jugoo_writes(self) -> None:
        lua = shutil.which("lua5.4") or shutil.which("lua")
        check = (
            "local ok, state = pcall(dofile, arg[1])\n"
            "print(not (ok and type(state) == 'table' and state.enabled == false))\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            ours = Path(tmp) / "jugoo_juegos.lua"
            ours.write_text(apply_hypr_config.OPTIONAL_MODULES["config/jugoo_juegos.lua"], encoding="utf-8")
            jugoo_off = Path(tmp) / "apagado.lua"
            jugoo_off.write_text("-- Generated by Jugoo\nreturn { enabled = false }\n", encoding="utf-8")
            results = [subprocess.run([lua, "-e", check.replace("arg[1]", repr(str(path)))],
                                      capture_output=True, text=True, check=True).stdout.strip()
                       for path in (ours, jugoo_off)]
        self.assertEqual(results, ["true", "false"])


class ProfileLayerTests(unittest.TestCase):
    def test_layer_keeps_hyprconfig_binds(self) -> None:
        text = (ROOT / "packaging" / "hyprland" / "aidycos.lua").read_text(encoding="utf-8")
        # Only app keys may replace a hyprConfig bind.
        own = [line for line in text.splitlines() if line.strip().startswith("bind_own(")]
        self.assertEqual(len(own), 4)
        self.assertIn("return M", text)
        installer = (ROOT / "scripts" / "install-debian-profile.sh").read_text(encoding="utf-8")
        self.assertIn("scripts/apply-hypr-config.py", installer)
        self.assertNotIn("HYPR_AIDYCOS_CONF", installer)
        self.assertNotIn("hypr/aidycos.conf", installer)


if __name__ == "__main__":
    import unittest.mock  # noqa: F401

    unittest.main()


def test_profile_runs_jugoo_installer_on_every_update_and_no_overlay():
    text = (ROOT / "scripts/install-debian-profile.sh").read_text(encoding="utf-8")
    assert 'python3 "${ROOT}/packaging/jugoo-overlay/install.py"' not in text
    call = 'bash "${jugoo_dir}/instalar.sh" --si --opcionales --sin-hypr'
    assert call in text
    # Fuera del bloque que se salta cuando el commit del fork no cambió.
    assert text.index('if [[ "${skip_jugoo_fetch}" == 1 ]]') < text.index('rm -rf "${staging_dir}"\n  fi\n') < text.index(call)
