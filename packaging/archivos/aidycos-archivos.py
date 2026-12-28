#!/usr/bin/env python3
"""Lo que hacía ``thunar --daemon`` en la sesión, sin Thunar.

- Monta las memorias y discos externos al conectarlos y los abre en AidyCExplorer.
- Atiende «mostrar en la carpeta» de navegadores y otras apps
  (``org.freedesktop.FileManager1``).
"""

from __future__ import annotations

import fcntl
import os
import sys
from pathlib import Path

import gi

gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib  # noqa: E402

EXPLORER = "aidycexplorer"
BUS_NAME = "org.freedesktop.FileManager1"
BUS_PATH = "/org/freedesktop/FileManager1"
INTERFACE = """
<node><interface name="org.freedesktop.FileManager1">
  <method name="ShowFolders"><arg type="as" direction="in"/><arg type="s" direction="in"/></method>
  <method name="ShowItems"><arg type="as" direction="in"/><arg type="s" direction="in"/></method>
  <method name="ShowItemProperties"><arg type="as" direction="in"/><arg type="s" direction="in"/></method>
</interface></node>
"""


def open_location(location: str) -> None:
    try:
        # GLib recoge el proceso al terminar; no deja zombis.
        GLib.spawn_async(
            ["/usr/bin/env", EXPLORER, "--", location],
            flags=GLib.SpawnFlags.STDOUT_TO_DEV_NULL | GLib.SpawnFlags.STDERR_TO_DEV_NULL,
        )
    except GLib.Error as error:
        print(f"aidycos-archivos: {error.message}", file=sys.stderr)


def should_mount(volume) -> bool:
    """Solo extraíbles: gvfs no marca las particiones internas."""
    return volume.get_mount() is None and volume.can_mount() and volume.should_automount()


def _ask_password(operation, message: str, *_args) -> None:
    """Discos cifrados: pide la clave con zenity sin bloquear el resto."""
    try:
        process = Gio.Subprocess.new(
            ["zenity", "--password", f"--title={message.splitlines()[0] if message else 'Disco cifrado'}"],
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE,
        )
    except GLib.Error:
        operation.reply(Gio.MountOperationResult.ABORTED)
        return

    def done(proc, result) -> None:
        try:
            _ok, out, _err = proc.communicate_utf8_finish(result)
        except GLib.Error:
            out = ""
        if proc.get_successful() and out:
            operation.set_password(out.rstrip("\n"))
            operation.reply(Gio.MountOperationResult.HANDLED)
        else:
            operation.reply(Gio.MountOperationResult.ABORTED)

    process.communicate_utf8_async(None, None, done)


def mount_volume(volume, *, show: bool) -> None:
    if not should_mount(volume):
        return
    operation = Gio.MountOperation()
    operation.connect("ask-password", _ask_password)

    def done(source, result) -> None:
        try:
            source.mount_finish(result)
        except GLib.Error as error:
            if not error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.ALREADY_MOUNTED):
                print(f"aidycos-archivos: {source.get_name()}: {error.message}", file=sys.stderr)
            return
        mount = source.get_mount()
        path = mount.get_root().get_path() if mount is not None else None
        if show and path:
            open_location(path)

    volume.mount(Gio.MountMountFlags.NONE, operation, None, done)


def _on_call(_conn, _sender, _path, _iface, method, params, invocation) -> None:
    uris = params.unpack()[0]
    if method == "ShowItemProperties":
        uris = uris[:1]
    for uri in uris[:5]:
        open_location(uri)
    invocation.return_value(None)


def _on_bus(connection, _name) -> None:
    info = Gio.DBusNodeInfo.new_for_xml(INTERFACE).interfaces[0]
    connection.register_object(BUS_PATH, info, _on_call, None, None)


def main() -> int:
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")
    lock = (runtime / "aidycos-archivos.lock").open("w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return 0
    Gio.bus_own_name(
        Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.REPLACE, _on_bus, None, None
    )
    monitor = Gio.VolumeMonitor.get()
    monitor.connect("volume-added", lambda _m, volume: mount_volume(volume, show=True))
    # Lo que ya estaba conectado al entrar se monta, pero no abre ventanas.
    for volume in monitor.get_volumes():
        mount_volume(volume, show=False)
    GLib.MainLoop().run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
