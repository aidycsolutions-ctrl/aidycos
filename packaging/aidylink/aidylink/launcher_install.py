"""Instala AidyC_launcher en un celular con adb: por cable o emparejando con un QR.

El QR es el de «Vincular dispositivo con código QR» de Android 11 o posterior: lleva un nombre y una
clave de un solo uso. Al escanearlo, el celular se anuncia en la red con ese nombre y adb lo empareja.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import socket
import string
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

PACKAGE = "co.aidyc.launcher"
APK_NAME = "AidyC_launcher.apk"
_ALPHABET = string.ascii_letters + string.digits
_PAIRING = "_adb-tls-pairing._tcp"
_CONNECT = "_adb-tls-connect._tcp"


class InstallError(Exception):
    """Lleva un mensaje que se puede enseñar tal cual."""


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Phone:
    serial: str
    model: str
    state: str

    @property
    def ready(self) -> bool:
        return self.state == "device"


def apk_path() -> Path | None:
    """El que instala AidyCOS, junto al código; AIDYC_LAUNCHER_APK sirve para probar otro."""
    chosen = os.environ.get("AIDYC_LAUNCHER_APK")
    places = [Path(chosen)] if chosen else [
        Path(__file__).resolve().parents[1] / "launcher" / APK_NAME,
        Path("/opt/aidyc/aidylink/launcher") / APK_NAME,
    ]
    return next((p for p in places if p.is_file()), None)


def problem() -> str:
    """Por qué no se puede instalar desde este PC, o vacío si se puede."""
    if not shutil.which("adb"):
        return "Falta el paquete «adb». Se instala al actualizar AidyCOS."
    if apk_path() is None:
        return "Falta AidyC_launcher en este PC. Llega al actualizar AidyCOS."
    return ""


def new_credentials() -> tuple[str, str]:
    def word(n: int) -> str:
        return "".join(secrets.choice(_ALPHABET) for _ in range(n))
    return f"aidyc-{word(8)}", word(12)


def qr_text(name: str, password: str) -> str:
    return f"WIFI:T:ADB;S:{name};P:{password};;"


# ── adb ──────────────────────────────────────────────────────────────

def adb(*args: str, timeout: float = 15, text: str | None = None) -> str:
    """La salida de adb, también cuando falla: ahí está el motivo."""
    try:
        done = subprocess.run(
            ["adb", *args], input=text if text is not None else "", timeout=timeout, text=True,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, errors="replace",
        )
    except subprocess.TimeoutExpired as exc:
        raise InstallError("El celular no respondió a tiempo. Mira si está desbloqueado y en la misma Wi‑Fi.") from exc
    except OSError as exc:
        raise InstallError(f"No se pudo usar adb: {exc}") from exc
    return done.stdout


def server_running() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", 5037), timeout=0.5):
            return True
    except OSError:
        return False


def start_server() -> bool:
    """Devuelve si hubo que arrancarlo: solo entonces nos toca pararlo."""
    if server_running():
        return False
    # Sin recoger la salida: el servidor se queda abierto y la heredaría.
    subprocess.run(["adb", "start-server"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=20, check=False)
    return True


def stop_server() -> None:
    subprocess.run(["adb", "kill-server"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL, timeout=10, check=False)


def parse_devices(output: str) -> list[Phone]:
    phones: dict[str, Phone] = {}
    for line in output.splitlines():
        parts = line.split()
        if len(parts) < 2 or line.startswith(("*", "List of")) or parts[0].startswith("emulator-"):
            continue
        model = next((p[6:] for p in parts[2:] if p.startswith("model:")), "")
        phones[parts[0]] = Phone(parts[0], model.replace("_", " ") or "Celular", parts[1])
    return list(phones.values())


def phones() -> list[Phone]:
    return parse_devices(adb("devices", "-l", timeout=5))


def parse_services(output: str) -> list[tuple[str, str, str]]:
    found = []
    for line in output.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[-2].rstrip(".").endswith("._tcp"):
            found.append((" ".join(parts[:-2]), parts[-2].rstrip("."), parts[-1]))
    return found


def _avahi_name(text: str) -> str:
    return re.sub(r"\\(\d{3})", lambda m: chr(int(m[1])), text)


def parse_avahi(output: str) -> list[tuple[str, str, str]]:
    """Las líneas resueltas de ``avahi-browse -p``; solo IPv4, que es lo que anuncia adb."""
    found = []
    for line in output.splitlines():
        parts = line.split(";")
        if len(parts) >= 9 and parts[0] == "=" and parts[2] == "IPv4":
            found.append((_avahi_name(parts[3]), parts[4], f"{parts[7]}:{parts[8]}"))
    return found


def _browse(kind: str) -> str:
    if not shutil.which("avahi-browse"):
        return ""
    try:
        # Un anuncio viejo que ya nadie contesta la alarga a 5 s: con menos se perdería el bueno.
        done = subprocess.run(["avahi-browse", "-rpt", kind], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=9, text=True, errors="replace")
    except (subprocess.TimeoutExpired, OSError):
        return ""
    return done.stdout


def services(kind: str, browsed: str | None = None) -> list[tuple[str, str, str]]:
    """Lo que ven adb y el sistema: el de adb falla en algunas redes o se queda con lo viejo."""
    seen = [s for s in parse_services(adb("mdns", "services", timeout=5)) if s[1] == kind]
    return list(dict.fromkeys(seen + parse_avahi(_browse(kind) if browsed is None else browsed)))


def base_name(name: str) -> str:
    """Al reactivar la depuración el celular se anuncia como ``nombre (2)``, y el anuncio viejo,
    con un puerto que ya no responde, sigue un rato en la red."""
    return re.sub(r" \(\d+\)$", "", name)


def reconnect(failed: dict[str, float], every: float = 20) -> bool:
    """Conecta los celulares ya vinculados que se anuncian; adb no siempre lo hace solo. Los que
    no lo están lo rechazan. ``failed`` recuerda cuándo falló cada dirección, para no insistir.
    Devuelve si hay alguno anunciado que no contesta: con la pantalla apagada pasa."""
    online = {p.serial for p in phones() if p.ready}
    found: dict[str, list[str]] = {}
    browsed = _browse(_CONNECT)
    for name, _kind, address in services(_CONNECT, browsed):
        found.setdefault(base_name(name), []).append(address)
    for name, addresses in found.items():
        if any(s == name or s.startswith((f"{name}.", f"{name} (")) or s in addresses for s in online):
            continue
        for address in addresses:
            if time.monotonic() - failed.get(address, -every) < every:
                continue
            if "connected to" in adb("connect", address, timeout=8):
                failed.pop(address, None)
                break
            failed[address] = time.monotonic()
    announced = {base_name(_avahi_name(p[3])) for p in (l.split(";") for l in browsed.splitlines()) if len(p) > 3 and p[0] == "+"}
    return not online and bool(announced - set(found))


def _wait(what: Callable[[], object], seconds: float, cancelled: Callable[[], bool], message: str):
    limit = time.monotonic() + seconds
    while True:
        if cancelled():
            raise Cancelled
        found = what()
        if found:
            return found
        if time.monotonic() >= limit:
            raise InstallError(message)
        time.sleep(1)


def pair(name: str, password: str, cancelled: Callable[[], bool], step: Callable[[str], None],
         seconds: float = 300) -> str:
    """Espera a que un celular escanee el QR y lo empareja. Devuelve su serial en adb."""
    address = _wait(
        lambda: next((a for n, _kind, a in services(_PAIRING) if n == name), ""),
        seconds, cancelled, "Nadie escaneó el código. Pulsa Reintentar para crear otro.",
    )
    step("Celular encontrado. Vinculando…")
    # La clave va por la entrada y no como argumento, que se ve en la lista de procesos.
    out = adb("pair", address, text=password + "\n", timeout=30)
    guid = re.search(r"\[guid=([^\]]+)\]", out)
    if "Successfully paired" not in out or not guid:
        raise InstallError("El celular no aceptó la vinculación. Pulsa Reintentar y escanea el código nuevo.")
    step("Vinculado. Conectando…")
    return _connected(guid[1], cancelled)


def _connected(guid: str, cancelled: Callable[[], bool]) -> str:
    """adb suele conectarse solo; si no, se le da la dirección que anuncia ese mismo celular."""
    tried: set[str] = set()

    def ready() -> str:
        online = {p.serial for p in phones() if p.ready}
        mine = [s for s in online if s == guid or s.startswith((f"{guid}.", f"{guid} ("))]
        if mine:
            return mine[0]
        for name, _kind, address in services(_CONNECT):
            if base_name(name) != guid:
                continue
            if address in online:
                return address
            if address not in tried:
                tried.add(address)
                adb("connect", address, timeout=15)
        return ""
    return _wait(ready, 40, cancelled, "Quedó vinculado, pero no se conectó. Apaga y enciende la depuración inalámbrica y pulsa Reintentar.")


def explain(output: str) -> str:
    """El motivo por el que Android no instaló, en palabras."""
    if "USER_RESTRICTED" in output:
        return ("El celular no permitió la instalación. En Xiaomi activa «Instalar vía USB» en las opciones de "
                "desarrollador y acepta el aviso que sale en la pantalla.")
    if "UPDATE_INCOMPATIBLE" in output or "signatures do not match" in output:
        return "Ya hay un AidyC_launcher firmado con otra clave. Desinstálalo en el celular y vuelve a intentarlo."
    if "VERSION_DOWNGRADE" in output:
        return "El celular ya tiene una versión más nueva. Actualiza AidyCOS en este PC."
    if "OLDER_SDK" in output:
        return "Hace falta Android 10 o posterior."
    if "INSUFFICIENT_STORAGE" in output:
        return "El celular no tiene espacio."
    if "unauthorized" in output:
        return "Acepta en el celular el aviso «¿Permitir depuración?» y vuelve a intentarlo."
    code = re.search(r"INSTALL_[A-Z_]+", output)
    return f"Android no lo instaló{f' ({code[0]})' if code else ''}. Mira si hay un aviso en el celular."


def installed_version(serial: str) -> str:
    found = re.search(r"versionName=(\S+)", adb("-s", serial, "shell", "dumpsys", "package", PACKAGE))
    return found[1] if found else ""


def install(serial: str) -> str:
    """Instala o actualiza conservando los ajustes, y abre el launcher. Devuelve la versión."""
    apk = apk_path()
    if apk is None:
        raise InstallError(problem())
    out = adb("-s", serial, "install", "-r", str(apk), timeout=180)
    if not re.search(r"^Success\b", out, re.M):
        raise InstallError(explain(out))
    adb("-s", serial, "shell", "am", "start", "-n", f"{PACKAGE}/.MainActivity")
    return installed_version(serial)
