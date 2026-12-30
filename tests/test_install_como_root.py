"""install.sh lanzado como root: el usuario normal debe poder leer la descarga."""

import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PERFIL = ROOT / "scripts/install-debian-profile.sh"


def _bootstrap(tmp_path, descarga):
    """Ejecuta la función real con los comandos de root sustituidos."""
    texto = PERFIL.read_text()
    inicio = texto.index("aidycos_bootstrap_from_root() {")
    funcion = texto[inicio : texto.index("\n}\n", inicio) + 3]
    origen = tmp_path / "origen"
    origen.mkdir()
    casa = tmp_path / "casa"
    casa.mkdir()
    guion = f"""set -euo pipefail
ROOT={origen}
aidycos_target_user() {{ echo roberto; }}
aidycos_ensure_sudoers_group_rule() {{ :; }}
apt-get() {{ :; }}
usermod() {{ :; }}
getent() {{ echo "roberto:x:1000:1000::{casa}:/bin/bash"; }}
chown() {{ echo "chown $*"; }}
exec() {{ echo "cwd $PWD"; echo "exec $*"; }}
{funcion}
aidycos_bootstrap_from_root --no-reboot
"""
    env = {k: v for k, v in os.environ.items() if k != "AIDYCOS_BOOTSTRAP_DIR"}
    if descarga:
        env["AIDYCOS_BOOTSTRAP_DIR"] = str(origen)
    salida = subprocess.run(
        ["bash", "-c", guion], env=env, capture_output=True, text=True, check=True
    ).stdout
    return salida, origen, casa


def test_entrega_la_descarga_antes_de_cambiar_de_usuario(tmp_path):
    salida, origen, casa = _bootstrap(tmp_path, True)
    assert f"chown -R roberto: {origen}" in salida
    assert salida.index("chown") < salida.index("exec runuser")
    assert f"cwd {casa}\n" in salida
    assert "--no-reboot" in salida


def test_un_checkout_no_cambia_de_dueno(tmp_path):
    salida, _, _ = _bootstrap(tmp_path, False)
    assert "chown" not in salida


def test_install_sh_indica_su_carpeta_temporal():
    texto = (ROOT / "install.sh").read_text()
    assert texto.index("export AIDYCOS_BOOTSTRAP_DIR") < texto.index(
        "scripts/install-debian-profile.sh"
    )
