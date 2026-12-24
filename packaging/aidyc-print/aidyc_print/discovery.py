"""Descubrimiento en la LAN con Avahi (mDNS/DNS-SD, ``_aidyc-print._tcp``).

* Publicar: un proceso hijo ``avahi-publish-service`` mientras el servidor LAN
  escucha. El anuncio desaparece con el proceso, así los demás ven la baja.
* Buscar: ``avahi-browse -prtk`` solo cuando se pide (sin consumo en reposo).

Si Avahi no está instalado o el Wi-Fi bloquea multicast, se puede añadir un
equipo a mano por su IP o nombre.
"""

from __future__ import annotations

import logging
import re
import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable

LOGGER = logging.getLogger(__name__)

SERVICE_TYPE = "_aidyc-print._tcp"
API_VERSION = "1"


@dataclass(frozen=True)
class Found:
    server_id: str
    name: str
    host: str      # nombre .local anunciado
    address: str   # IP resuelta
    port: int
    api: str


_ESCAPE = re.compile(r"\\(\d{3}|.)")


def _unescape(text: str) -> str:
    def repl(match: re.Match[str]) -> str:
        value = match.group(1)
        return chr(int(value)) if value.isdigit() else value

    return _ESCAPE.sub(repl, text)


def _split_fields(line: str) -> list[str]:
    """Separa por «;» respetando los escapes ``\\;`` de avahi."""
    fields, current, i = [], [], 0
    while i < len(line):
        ch = line[i]
        if ch == "\\" and i + 1 < len(line):
            current.append(line[i:i + 2])
            i += 2
            continue
        if ch == ";":
            fields.append("".join(current))
            current = []
        else:
            current.append(ch)
        i += 1
    fields.append("".join(current))
    return fields


def _parse_txt(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for item in re.findall(r'"((?:[^"\\]|\\.)*)"', text):
        key, sep, value = _unescape(item).partition("=")
        if sep:
            values[key.strip().lower()] = value.strip()
    return values


def parse_browse(output: str, *, own_server_id: str | None = None) -> list[Found]:
    """Lee la salida de ``avahi-browse -prtk``. Un equipo por ``server_id``; IPv4 primero."""
    best: dict[str, Found] = {}
    for line in output.splitlines():
        if not line.startswith("="):
            continue
        fields = _split_fields(line)
        if len(fields) < 10:
            continue
        _, _iface, _proto, name, stype, _domain, host, address, port, txt = fields[:10]
        if _unescape(stype) != SERVICE_TYPE:
            continue
        info = _parse_txt(txt)
        server_id = info.get("server_id", "")
        if not server_id or server_id == own_server_id:
            continue
        try:
            port_number = int(port)
        except ValueError:
            continue
        found = Found(
            server_id=server_id,
            name=_unescape(name),
            host=_unescape(host),
            address=address,
            port=port_number,
            api=info.get("api", ""),
        )
        previous = best.get(server_id)
        if previous is None or _rank(found) < _rank(previous):
            best[server_id] = found
    return sorted(best.values(), key=lambda f: f.name.casefold())


def _rank(found: Found) -> int:
    """IPv4 primero; luego IPv6 global/ULA; el enlace local (necesita interfaz) al final."""
    if ":" not in found.address:
        return 0
    return 2 if found.address.lower().startswith("fe80") else 1


Runner = Callable[[list[str], float], str]


def _run(argv: list[str], timeout: float) -> str:
    completed = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
    return completed.stdout or ""


class AvahiBrowser:
    def __init__(self, runner: Runner | None = None, *, timeout: float = 6.0) -> None:
        self._runner = runner or _run
        self.timeout = timeout

    def available(self) -> bool:
        return self._runner is not _run or shutil.which("avahi-browse") is not None

    def browse(self, *, own_server_id: str | None = None) -> list[Found]:
        if not self.available():
            raise RuntimeError("Falta avahi-browse (paquete avahi-utils).")
        try:
            output = self._runner(["avahi-browse", "-prtk", SERVICE_TYPE], self.timeout)
        except subprocess.TimeoutExpired as error:
            output = error.stdout.decode() if isinstance(error.stdout, bytes) else (error.stdout or "")
        return parse_browse(output, own_server_id=own_server_id)


class AvahiPublisher:
    """Anuncia este equipo mientras el proceso hijo vive."""

    def __init__(self, *, command: str = "avahi-publish-service") -> None:
        self._command = command
        self._proc: subprocess.Popen[bytes] | None = None
        self._args: tuple[str, int, str] | None = None

    def start(self, name: str, port: int, server_id: str) -> bool:
        args = (name, port, server_id)
        if self._proc is not None and self._proc.poll() is None and self._args == args:
            return True
        self.stop()
        if shutil.which(self._command) is None:
            LOGGER.warning("no se anuncia en la red: falta %s (avahi-utils)", self._command)
            return False
        try:
            self._proc = subprocess.Popen(
                [
                    self._command, "-s", name[:63], SERVICE_TYPE, str(port),
                    f"server_id={server_id}", f"api={API_VERSION}",
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError as error:
            LOGGER.warning("no se pudo anunciar en la red: %s", error)
            self._proc = None
            return False
        self._args = args
        LOGGER.info("anunciado en la red como «%s» (%s, puerto %d)", name, SERVICE_TYPE, port)
        return True

    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def stop(self) -> None:
        proc, self._proc = self._proc, None
        self._args = None
        if proc is None:
            return
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=3)
