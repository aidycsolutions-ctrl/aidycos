"""Proceso del servicio: ``aidyc-print serve``."""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading

from . import __version__, paths
from .config import load_config
from .cups_local import CupsBackend, PycupsBackend
from .engine import PrintEngine
from .local_api import LocalApiServer
from .network import Network
from .store import Store

LOGGER = logging.getLogger("aidyc_print")
DB_NAME = "aidyc-print.db"


def configure_logging(verbose: bool = False) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    if os.environ.get("JOURNAL_STREAM"):
        # journald pone la fecha y el nombre del servicio.
        fmt = "%(levelname)s %(name)s: %(message)s"
    else:
        fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    logging.basicConfig(level=level, format=fmt)


def sd_notify(message: str) -> None:
    """Avisa a systemd (Type=notify). Sin NOTIFY_SOCKET no hace nada."""
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):
        address = "\0" + address[1:]
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.connect(address)
            sock.sendall(message.encode("utf-8"))
    except OSError as error:
        LOGGER.warning("no se pudo avisar a systemd: %s", error)


def serve(*, cups: CupsBackend | None = None, socket_mode: int | None = None) -> int:
    state = paths.state_dir()
    config = load_config(state_dir=state)
    store = Store(state / DB_NAME)
    backend = cups or PycupsBackend()
    engine = PrintEngine(config, store, backend, state / "spool")
    network = Network(config, store, state)
    network.attach(engine)
    mode = socket_mode if socket_mode is not None else int(
        os.environ.get("AIDYC_PRINT_SOCKET_MODE", "660"), 8
    )
    server = LocalApiServer(paths.socket_path(), engine, mode=mode)

    stopping = threading.Event()

    def _stop(signum, _frame) -> None:
        LOGGER.info("señal %s: deteniendo", signal.Signals(signum).name)
        stopping.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)

    engine.recover()
    engine.start()
    server.serve_in_thread()
    try:
        network.start()
    except Exception:  # sin red el servicio sigue imprimiendo en local
        LOGGER.exception("no se pudo activar la impresión en red")
    LOGGER.info(
        "AidyC Print %s listo: equipo «%s» (%s), socket %s, datos %s",
        __version__,
        config.display_name,
        config.server_id,
        server.socket_path,
        state,
    )
    sd_notify(f"READY=1\nSTATUS=Escuchando en {server.socket_path}")
    try:
        stopping.wait()
    finally:
        sd_notify("STOPPING=1")
        server.shutdown()
        server.server_close()
        network.stop()
        engine.stop()
        store.close()
    LOGGER.info("AidyC Print detenido")
    return 0

