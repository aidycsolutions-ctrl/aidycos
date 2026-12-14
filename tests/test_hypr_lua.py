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


class ProfileLayerTests(unittest.TestCase):
    def test_layer_keeps_hyprconfig_binds(self) -> None:
        text = (ROOT / "packaging" / "hyprland" / "aidycos.lua").read_text(encoding="utf-8")
        # Only app keys may replace a hyprConfig bind.
        own = [line for line in text.splitlines() if line.strip().startswith("bind_own(")]
        self.assertEqual(len(own), 3)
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
