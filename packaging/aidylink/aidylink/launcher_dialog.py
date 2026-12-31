"""Ventana de AidyChat para instalar AidyC_launcher en un celular."""

from __future__ import annotations

import threading
from typing import Any, Callable

from gi.repository import GLib, Gtk

from . import launcher_install as installer
from .daemon import control_request

_FIRST_TIME = (
    "<b>Solo la primera vez en cada celular</b>\n"
    "1. Ajustes → Acerca del teléfono: toca 7 veces el <b>número de compilación</b> "
    "(en Xiaomi, la <b>versión del sistema</b>).\n"
    "2. En <b>Opciones de desarrollador</b> activa <b>Depuración inalámbrica</b>. "
    "En Xiaomi, activa también <b>Instalar vía USB</b>."
)
_NOW = (
    "<b>Ahora</b>\n"
    "3. Con el celular en la misma Wi‑Fi que este PC, toca <b>Depuración inalámbrica</b> → "
    "<b>Vincular dispositivo con código QR</b> y escanea este código.\n"
    "No sirve la cámara normal: tiene que ser desde ahí."
)
_AFTER = (
    "<b>En el celular</b>\n"
    "1. Elige AidyC_launcher como <b>pantalla de inicio</b>.\n"
    "2. Abre el panel del PC, toca <b>Conectar</b> y escribe este código:"
)
_PERMISSIONS = (
    "3. En su Configuración activa lo que quieras usar: <b>Gestos</b>, <b>Avisos</b> y <b>Archivos</b>.\n"
    "4. Cuando termines puedes apagar la <b>depuración inalámbrica</b>."
)


def _text(markup: str = "") -> Gtk.Label:
    label = Gtk.Label(xalign=0, wrap=True)
    label.set_max_width_chars(46)
    label.set_markup(markup)
    return label


class LauncherDialog(Gtk.Dialog):
    def __init__(self, parent: Gtk.Window | None, qr_image: Callable[[str], Gtk.Widget | None]) -> None:
        super().__init__(title="Instalar AidyC en un celular", transient_for=parent, flags=0)
        self._qr_image = qr_image
        self._closed = threading.Event()
        self._attempt = threading.Event()   # al ponerse, el intento en marcha se abandona
        self._busy = False
        self._started_server = False
        self._listed: tuple[list[installer.Phone], bool] | None = None
        self._unreachable: dict[str, float] = {}
        self._looking = threading.Lock()
        self._retry = self.add_button("Reintentar", Gtk.ResponseType.APPLY)
        self.add_button("Cerrar", Gtk.ResponseType.CLOSE)
        self.set_default_size(620, 440)

        self._stack = Gtk.Stack()
        self._stack.set_border_width(16)
        self.get_content_area().pack_start(self._stack, True, True, 0)
        self._stack.add_named(self._scan_page(), "scan")
        self._stack.add_named(self._done_page(), "done")

        self.connect("response", self._on_response)
        self.connect("destroy", self._on_destroy)
        self.show_all()
        self._retry.hide()

        reason = installer.problem()
        if reason:
            self._fail(reason, retry=False)
            return
        self._say("Preparando…")
        self._background(self._prepare)

    # ── Páginas ──────────────────────────────────────────────────────

    def _scan_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        top = Gtk.Box(spacing=20)
        steps = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        steps.pack_start(_text(_FIRST_TIME), False, False, 0)
        steps.pack_start(_text(_NOW), False, False, 0)
        top.pack_start(steps, True, True, 0)
        self._qr = Gtk.Box()
        self._qr.set_size_request(220, 220)
        self._qr.set_valign(Gtk.Align.START)
        top.pack_start(self._qr, False, False, 0)
        page.pack_start(top, False, False, 0)
        status = Gtk.Box(spacing=8)
        self._spinner = Gtk.Spinner()
        self._status = _text()
        self._status.set_max_width_chars(70)
        status.pack_start(self._spinner, False, False, 0)
        status.pack_start(self._status, True, True, 0)
        page.pack_start(status, False, False, 0)
        self._phones = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.pack_start(self._phones, False, False, 0)
        return page

    def _done_page(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self._result = _text()
        self._code = Gtk.Label(selectable=True)
        for widget in (self._result, _text(_AFTER), self._code, _text(_PERMISSIONS)):
            if isinstance(widget, Gtk.Label) and widget is not self._code:
                widget.set_max_width_chars(70)
            page.pack_start(widget, False, False, 0)
        return page

    # ── Estado ───────────────────────────────────────────────────────

    def _say(self, text: str, busy: bool = True) -> None:
        self._status.set_text(text)
        self._spinner.set_visible(busy)
        (self._spinner.start if busy else self._spinner.stop)()

    def _fail(self, text: str, retry: bool = True) -> None:
        self._say(f"⚠ {text}", busy=False)
        self._show_qr("")
        self._retry.set_visible(retry)

    def _show_qr(self, text: str) -> None:
        for child in self._qr.get_children():
            child.destroy()
        if text:
            image = self._qr_image(text) or _text("No se pudo dibujar el código: falta python3-qrcode.")
            self._qr.pack_start(image, True, True, 0)
            self._qr.show_all()

    def _background(self, work: Callable[..., Any], *args: Any) -> None:
        threading.Thread(target=work, args=args, daemon=True, name="aidychat-launcher").start()

    def _later(self, action: Callable[..., None], *args: Any) -> None:
        """Vuelve al hilo de la ventana, salvo que ya se haya cerrado."""
        def run() -> bool:
            if not self._closed.is_set():
                action(*args)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(run)

    # ── Vincular ─────────────────────────────────────────────────────

    def _prepare(self) -> None:
        try:
            self._started_server = installer.start_server()
        except Exception as exc:
            self._later(self._fail, f"No se pudo arrancar adb: {exc}")
            return
        if self._closed.is_set():
            self._release()
            return
        self._later(self._wait_for_scan)
        self._later(self._watch_phones)

    def _wait_for_scan(self) -> None:
        self._attempt.set()
        self._attempt = attempt = threading.Event()
        self._retry.hide()
        name, password = installer.new_credentials()
        self._show_qr(installer.qr_text(name, password))
        self._say("Esperando a que un celular escanee el código…")
        self._background(self._pair, name, password, attempt)

    def _pair(self, name: str, password: str, attempt: threading.Event) -> None:
        def step(text: str) -> None:
            self._later(lambda: None if attempt.is_set() else self._say(text))
        try:
            serial = installer.pair(name, password, lambda: attempt.is_set() or self._closed.is_set(), step)
        except installer.Cancelled:
            return
        except installer.InstallError as exc:
            self._later(lambda text=str(exc): None if attempt.is_set() else self._fail(text))
            return
        self._later(lambda: None if attempt.is_set() else self._install(serial))

    # ── Celulares ya conectados ──────────────────────────────────────

    def _watch_phones(self) -> None:
        def look() -> None:
            if not self._looking.acquire(blocking=False):
                return      # la búsqueda anterior sigue
            try:
                asleep = installer.reconnect(self._unreachable)
            except installer.InstallError:
                asleep = False
            finally:
                self._looking.release()
            try:
                found = [p for p in installer.phones() if p.state in ("device", "unauthorized")]
            except installer.InstallError:
                found = []
            self._later(self._list_phones, found, asleep)

        def tick() -> bool:
            if self._closed.is_set() or self._stack.get_visible_child_name() != "scan":
                return GLib.SOURCE_REMOVE
            if not self._busy:
                self._background(look)
            return GLib.SOURCE_CONTINUE
        self._background(look)
        GLib.timeout_add_seconds(3, tick)

    def _list_phones(self, found: list[installer.Phone], asleep: bool = False) -> None:
        if self._busy or (found, asleep) == self._listed:
            return
        self._listed = (found, asleep)
        for child in self._phones.get_children():
            child.destroy()
        if found:
            self._phones.pack_start(_text("<b>Celulares ya conectados a este PC</b>"), False, False, 0)
        elif asleep:
            self._phones.pack_start(_text("Hay un celular en la red que no responde. <b>Enciende su pantalla</b> y espera unos segundos."), False, False, 0)
        for phone in found:
            row = Gtk.Box(spacing=8)
            how = "por Wi‑Fi" if "_adb-tls" in phone.serial or ":" in phone.serial else "por cable"
            detail = how if phone.ready else "acepta el aviso «¿Permitir depuración?» en su pantalla"
            row.pack_start(_text(GLib.markup_escape_text(f"{phone.model} · {detail}")), True, True, 0)
            if phone.ready:
                button = Gtk.Button(label="Instalar o actualizar")
                button.connect("clicked", lambda _b, serial=phone.serial: self._install(serial))
                row.pack_start(button, False, False, 0)
            self._phones.pack_start(row, False, False, 0)
        self._phones.show_all()

    # ── Instalar ─────────────────────────────────────────────────────

    def _install(self, serial: str) -> None:
        if self._busy:
            return
        self._busy = True
        self._attempt.set()
        self._retry.hide()
        self._show_qr("")
        self._phones.set_sensitive(False)
        self._say("Instalando AidyC_launcher… Si el celular pregunta, acepta.")
        self._background(self._install_work, serial)

    def _install_work(self, serial: str) -> None:
        try:
            version = installer.install(serial)
        except installer.InstallError as exc:
            self._finish_install("", str(exc), "")
            return
        try:
            code = str(control_request({"cmd": "pair_info"}, timeout=3.0).get("group_code") or "")
        except Exception:
            code = ""
        self._finish_install(version, "", code)

    def _finish_install(self, version: str, error: str, code: str) -> None:
        self._later(self._installed, version, error, code)
        if self._closed.is_set():   # se cerró a mitad: al cerrar no se paró el servidor
            self._release()

    def _installed(self, version: str, error: str, code: str) -> None:
        self._busy = False
        self._phones.set_sensitive(True)
        if error:
            self._fail(error)
            return
        self._say("", busy=False)
        self._result.set_markup(f"<span size='x-large' weight='bold'>✓ AidyC_launcher {GLib.markup_escape_text(version)} instalado</span>")
        self._code.set_markup(
            f"<span size='xx-large' weight='bold'>{GLib.markup_escape_text(code)}</span>" if code
            else "Está en Ajustes → Emparejar / código de grupo")
        self._stack.set_visible_child_name("done")

    # ── Cerrar ───────────────────────────────────────────────────────

    def _on_response(self, _dialog: Gtk.Dialog, response: int) -> None:
        if response == Gtk.ResponseType.APPLY:
            self._wait_for_scan()
        else:
            self.destroy()

    def _on_destroy(self, _dialog: Gtk.Dialog) -> None:
        self._closed.set()
        self._attempt.set()
        # Con una instalación en marcha, parar el servidor la cortaría a medias.
        if not self._busy:
            threading.Thread(target=self._release, name="aidychat-launcher-fin").start()

    def _release(self) -> None:
        if self._started_server:
            self._started_server = False
            try:
                installer.stop_server()
            except Exception:
                pass
