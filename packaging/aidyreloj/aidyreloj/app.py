"""Single Reloj process: window, ticking and ringing.

A plain ``Gio.Application`` (not ``Gtk.Application``) gives the single-instance
hand-over without replacing the window class: the window keeps the
``aidyreloj`` app_id, so the dock and hyprbars recognise it.
"""

from __future__ import annotations

import copy
import time

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import core  # noqa: E402
from .branding import apply_branding, load_logo_pixbuf  # noqa: E402
from .sound import Ringer, notify  # noqa: E402

APPLICATION_ID = "com.aidycos.Reloj"
TEAL = "#0B3D4A"
MINT = "#3DDC97"
BG = "#F4F7F8"
INK = "#102027"
ALERT = "#C0392B"
FAST_TICK_MS = 100
SLOW_TICK_MS = 1000
CHECKED_SAVE_SECONDS = 60
TAB_TITLES = (("alarmas", "Alarmas"), ("cronometro", "Cronómetro"), ("temporizador", "Temporizador"))
QUICK_TIMERS = ((60, "1 min"), (300, "5 min"), (600, "10 min"), (900, "15 min"), (1800, "30 min"), (3600, "1 h"))


def _install_style() -> None:
    css = Gtk.CssProvider()
    css.load_from_data(
        f"""
        window.aidyreloj, window.aidyreloj * {{ color: {INK}; }}
        window.aidyreloj {{ background: {BG}; }}
        .reloj-header {{ background: {TEAL}; padding: 10px 12px; }}
        .reloj-header label {{ color: #ffffff; }}
        .reloj-now {{ font-size: 18px; font-weight: bold; }}
        .reloj-tabs {{ background: #ffffff; padding: 6px; }}
        .reloj-tabs button {{
            background: #E8EEF0; border: none; box-shadow: none; border-radius: 8px; padding: 4px 14px; font-weight: 600;
        }}
        .reloj-tabs button:checked, .reloj-tabs button:checked label {{ background: {TEAL}; color: #ffffff; }}
        .reloj-big {{ font-size: 54px; font-weight: bold; font-feature-settings: "tnum"; }}
        .reloj-mid {{ font-size: 30px; font-weight: bold; font-feature-settings: "tnum"; }}
        .reloj-dim {{ color: #5b6b73; }}
        .reloj-card {{ background: #ffffff; border-radius: 12px; padding: 10px 12px; }}
        .reloj-off, .reloj-off * {{ color: #9aa7ad; }}
        button.reloj-main, button.reloj-main label {{
            background: {MINT}; color: {TEAL}; font-weight: bold; border-radius: 22px; padding: 8px 22px;
        }}
        button.reloj-soft {{ background: #E8EEF0; border-radius: 22px; padding: 8px 18px; font-weight: 600; }}
        button.reloj-quick {{ background: #ffffff; border: 1px solid #cfd8dc; border-radius: 16px; padding: 4px 10px; }}
        button.reloj-icon {{ background: transparent; border: none; box-shadow: none; padding: 4px; min-width: 30px; }}
        button.reloj-icon:hover {{ background: #E8EEF0; }}
        button.reloj-day {{ background: #E8EEF0; border: none; box-shadow: none; min-width: 30px; border-radius: 15px; padding: 2px; }}
        window.aidyreloj entry, window.aidyreloj spinbutton {{
            background: #ffffff; color: {INK}; border: 1px solid #cfd8dc; box-shadow: none;
        }}
        window.aidyreloj spinbutton button {{ background: #E8EEF0; color: {INK}; border-color: #cfd8dc; box-shadow: none; }}
        window.aidyreloj switch {{ background: #cfd8dc; border-color: #b0bec5; }}
        window.aidyreloj switch:checked {{ background: {MINT}; }}
        window.aidyreloj switch slider {{ background: #ffffff; border-color: #b0bec5; }}
        window.aidyreloj switch label, window.aidyreloj switch image {{ color: transparent; }}
        button.reloj-day:checked, button.reloj-day:checked label {{ background: {TEAL}; color: #ffffff; }}
        .reloj-ringing {{ background: {ALERT}; padding: 12px; }}
        .reloj-ringing label {{ color: #ffffff; font-weight: bold; font-size: 16px; }}
        .reloj-ringing button, .reloj-ringing button label {{
            background: #ffffff; color: {ALERT}; font-weight: bold; border-radius: 18px; padding: 6px 16px;
        }}
        progressbar trough {{ min-height: 6px; border-radius: 3px; background: #E8EEF0; border: none; }}
        progressbar progress {{ min-height: 6px; border-radius: 3px; background: {MINT}; }}
        """.encode()
    )
    Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER)


def _css(widget: Gtk.Widget, *classes: str) -> Gtk.Widget:
    for name in classes:
        widget.get_style_context().add_class(name)
    return widget


def _label(text: str = "", *classes: str, xalign: float = 0.0) -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.set_xalign(xalign)
    _css(label, *classes)
    return label


def _button(text: str, handler, *classes: str, tooltip: str = "") -> Gtk.Button:
    button = Gtk.Button(label=text)
    button.connect("clicked", lambda _b: handler())
    _css(button, *classes)
    if tooltip:
        button.set_tooltip_text(tooltip)
    return button


def _icon_button(icon: str, handler, tooltip: str) -> Gtk.Button:
    button = Gtk.Button.new_from_icon_name(icon, Gtk.IconSize.BUTTON)
    button.connect("clicked", lambda _b: handler())
    button.set_tooltip_text(tooltip)
    return _css(button, "reloj-icon")


def _spin(upper: int, value: int, width: int = 2) -> Gtk.SpinButton:
    spin = Gtk.SpinButton.new_with_range(0, upper, 1)
    spin.set_value(value)
    spin.set_width_chars(width)
    spin.set_numeric(True)
    spin.set_wrap(True)
    spin.connect("output", _two_digits)
    return spin


def _later(action, *args) -> None:
    """Run after the current signal: list rows rebuild and destroy their own buttons."""

    def run() -> bool:
        action(*args)
        return False

    GLib.idle_add(run)


def _two_digits(spin: Gtk.SpinButton) -> bool:
    spin.set_text(f"{int(spin.get_value()):02d}")
    return True


class RelojWindow(Gtk.Window):
    def __init__(self, app: "RelojApp") -> None:
        super().__init__(title="Reloj")
        self.app = app
        self.set_default_size(440, 620)
        _css(self, "aidyreloj")
        apply_branding(self)
        self.connect("delete-event", self._on_delete)
        self.connect("key-press-event", self._on_key)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.add(root)
        root.pack_start(self._build_header(), False, False, 0)
        root.pack_start(self._build_ringing(), False, False, 0)

        self.stack = Gtk.Stack()
        self.stack.set_transition_type(Gtk.StackTransitionType.CROSSFADE)
        self.stack.set_transition_duration(120)
        switcher = Gtk.StackSwitcher(stack=self.stack, halign=Gtk.Align.CENTER)
        tabs = _css(Gtk.Box(), "reloj-tabs")
        tabs.pack_start(switcher, True, False, 0)
        root.pack_start(tabs, False, False, 0)
        root.pack_start(self.stack, True, True, 0)

        self.stack.add_titled(self._build_alarms(), "alarmas", "Alarmas")
        self.stack.add_titled(self._build_stopwatch(), "cronometro", "Cronómetro")
        self.stack.add_titled(self._build_timers(), "temporizador", "Temporizador")
        self._lists_key: tuple = ()
        self._laps_count = -1

    # --- layout --------------------------------------------------------------

    def _build_header(self) -> Gtk.Box:
        header = _css(Gtk.Box(spacing=8), "reloj-header")
        logo = load_logo_pixbuf(28)
        if logo is not None:
            header.pack_start(Gtk.Image.new_from_pixbuf(logo), False, False, 0)
        title = Gtk.Label()
        title.set_markup("<span size='large'><b>Reloj</b></span>")
        header.pack_start(title, False, False, 0)
        self.now_label = _label("", "reloj-now", xalign=1)
        header.pack_end(self.now_label, False, False, 0)
        return header

    def _build_ringing(self) -> Gtk.Revealer:
        self.ringing_revealer = Gtk.Revealer()
        box = _css(Gtk.Box(spacing=8), "reloj-ringing")
        self.ringing_label = _label("", xalign=0)
        self.ringing_label.set_line_wrap(True)
        box.pack_start(self.ringing_label, True, True, 0)
        self.snooze_button = _button("Posponer 5 min", self.app.snooze)
        box.pack_start(self.snooze_button, False, False, 0)
        box.pack_start(_button("Detener", self.app.stop_ringing), False, False, 0)
        self.ringing_revealer.add(box)
        return self.ringing_revealer

    def _scroller(self, child: Gtk.Widget) -> Gtk.ScrolledWindow:
        scroll = Gtk.ScrolledWindow()
        scroll.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroll.add(child)
        return scroll

    def _build_alarms(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=12)
        add = _css(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8), "reloj-card")
        row = Gtk.Box(spacing=6)
        self.alarm_hour = _spin(23, 7)
        self.alarm_minute = _spin(59, 0)
        row.pack_start(self.alarm_hour, False, False, 0)
        row.pack_start(_label(":", "reloj-mid"), False, False, 0)
        row.pack_start(self.alarm_minute, False, False, 0)
        self.alarm_name = Gtk.Entry(placeholder_text="Nombre (opcional)")
        row.pack_start(self.alarm_name, True, True, 0)
        add.pack_start(row, False, False, 0)
        days = Gtk.Box(spacing=4)
        self.day_buttons: list[Gtk.ToggleButton] = []
        for index, short in enumerate(core.DAY_SHORT):
            toggle = _css(Gtk.ToggleButton(label=short), "reloj-day")
            toggle.set_tooltip_text(core.DAY_NAMES[index].capitalize())
            days.pack_start(toggle, False, False, 0)
            self.day_buttons.append(toggle)
        days.pack_end(_button("Añadir alarma", self._add_alarm, "reloj-main"), False, False, 0)
        add.pack_start(days, False, False, 0)
        add.pack_start(_label("Sin días marcados suena una sola vez.", "reloj-dim"), False, False, 0)
        page.pack_start(add, False, False, 0)

        self.alarm_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.pack_start(self._scroller(self.alarm_list), True, True, 0)
        return page

    def _build_stopwatch(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin=12)
        self.watch_label = _label("00:00,0", "reloj-big", xalign=0.5)
        page.pack_start(self.watch_label, False, False, 18)
        buttons = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        self.watch_reset = _button("Reiniciar", self.app.stopwatch_reset, "reloj-soft")
        self.watch_toggle = _button("Iniciar", self.app.stopwatch_toggle, "reloj-main", tooltip="Espacio")
        self.watch_lap = _button("Vuelta", self.app.stopwatch_lap, "reloj-soft", tooltip="V")
        for button in (self.watch_reset, self.watch_toggle, self.watch_lap):
            buttons.pack_start(button, False, False, 0)
        page.pack_start(buttons, False, False, 0)
        self.lap_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        page.pack_start(self._scroller(self.lap_list), True, True, 0)
        return page

    def _build_timers(self) -> Gtk.Widget:
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, margin=12)
        add = _css(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8), "reloj-card")
        row = Gtk.Box(spacing=6)
        self.timer_h = _spin(23, 0)
        self.timer_m = _spin(59, 5)
        self.timer_s = _spin(59, 0)
        for spin, unit in ((self.timer_h, "h"), (self.timer_m, "min"), (self.timer_s, "s")):
            row.pack_start(spin, False, False, 0)
            row.pack_start(_label(unit, "reloj-dim"), False, False, 0)
        self.timer_name = Gtk.Entry(placeholder_text="Nombre (opcional)")
        row.pack_start(self.timer_name, True, True, 0)
        add.pack_start(row, False, False, 0)
        quick = Gtk.Box(spacing=4)
        for seconds, text in QUICK_TIMERS:
            quick.pack_start(
                _button(text, lambda s=seconds: self.app.add_timer(s, ""), "reloj-quick", tooltip=f"Iniciar {text}"),
                False,
                False,
                0,
            )
        quick.pack_end(_button("Iniciar", self._add_timer, "reloj-main"), False, False, 0)
        add.pack_start(quick, False, False, 0)
        page.pack_start(add, False, False, 0)
        self.timer_list = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        page.pack_start(self._scroller(self.timer_list), True, True, 0)
        return page

    # --- input ---------------------------------------------------------------

    def _add_alarm(self) -> None:
        days = [index for index, toggle in enumerate(self.day_buttons) if toggle.get_active()]
        self.app.add_alarm(
            int(self.alarm_hour.get_value()),
            int(self.alarm_minute.get_value()),
            self.alarm_name.get_text(),
            days,
        )
        self.alarm_name.set_text("")

    def _add_timer(self) -> None:
        seconds = self.timer_h.get_value() * 3600 + self.timer_m.get_value() * 60 + self.timer_s.get_value()
        if seconds <= 0:
            return
        self.app.add_timer(seconds, self.timer_name.get_text())
        self.timer_name.set_text("")

    def _on_delete(self, *_args) -> bool:
        self.hide()
        self.app.window_hidden()
        return True

    def _on_key(self, _window, event: Gdk.EventKey) -> bool:
        if isinstance(self.get_focus(), Gtk.Entry):
            return False
        name = Gdk.keyval_name(event.keyval) or ""
        if name == "Escape" and self.app.state["ringing"]:
            self.app.stop_ringing()
            return True
        if self.stack.get_visible_child_name() == "cronometro":
            if name == "space":
                self.app.stopwatch_toggle()
                return True
            if name in {"v", "V"}:
                self.app.stopwatch_lap()
                return True
        return False

    # --- refresh -------------------------------------------------------------

    def show_tab(self, tab: str) -> None:
        if tab in dict(TAB_TITLES):
            self.stack.set_visible_child_name(tab)

    def refresh(self, state: core.State, now: float) -> None:
        self.now_label.set_text(time.strftime("%H:%M", time.localtime(now)))

        ringing = state["ringing"]
        self.ringing_revealer.set_reveal_child(bool(ringing))
        if ringing:
            self.ringing_label.set_text("⏰ " + " · ".join(item["title"] for item in ringing))
            self.snooze_button.set_visible(any(item["kind"] == "alarm" for item in ringing))

        running = core.stopwatch_running(state)
        elapsed = core.stopwatch_elapsed(state, now)
        self.watch_label.set_text(core.format_clock(elapsed, tenths=True))
        self.watch_toggle.set_label("Pausar" if running else ("Continuar" if elapsed else "Iniciar"))
        self.watch_lap.set_sensitive(running)
        self.watch_reset.set_sensitive(bool(elapsed))
        laps = state["stopwatch"]["laps"]
        if len(laps) != self._laps_count:
            self._laps_count = len(laps)
            self._fill_laps(laps)

        key = (
            tuple((t["id"], t["label"], t["duration"], t["ends_at"] is None) for t in state["timers"]),
            tuple((a["id"], a["hour"], a["minute"], a["label"], tuple(a["days"]), a["enabled"]) for a in state["alarms"]),
        )
        if key != self._lists_key:
            self._lists_key = key
            self._fill_timers(state["timers"])
            self._fill_alarms(state["alarms"])
        for timer, (remaining, progress) in zip(state["timers"], self._timer_widgets):
            left = core.timer_remaining(timer, now)
            remaining.set_text(core.format_clock(left + 0.999))
            progress.set_fraction(max(0.0, min(1.0, left / timer["duration"])))
        for alarm, next_label in zip(state["alarms"], self._alarm_widgets):
            next_label.set_text(f"{core.describe_days(alarm['days']).capitalize()} · {core.describe_next(alarm, now)}")

    @staticmethod
    def _clear(box: Gtk.Box) -> None:
        for child in box.get_children():
            box.remove(child)
            child.destroy()

    def _fill_laps(self, laps: list[float]) -> None:
        self._clear(self.lap_list)
        previous = 0.0
        rows = []
        for index, total in enumerate(laps, start=1):
            rows.append((index, total - previous, total))
            previous = total
        for index, split, total in reversed(rows):
            row = Gtk.Box(spacing=8, margin_start=24, margin_end=24)
            row.pack_start(_label(f"Vuelta {index}", "reloj-dim"), True, True, 0)
            row.pack_start(_label(core.format_clock(split, tenths=True), xalign=1), False, False, 0)
            row.pack_start(_label(core.format_clock(total, tenths=True), "reloj-dim", xalign=1), False, False, 12)
            self.lap_list.pack_start(row, False, False, 0)
        self.lap_list.show_all()

    def _fill_timers(self, timers: list[dict]) -> None:
        self._clear(self.timer_list)
        self._timer_widgets: list[tuple[Gtk.Label, Gtk.ProgressBar]] = []
        if not timers:
            self.timer_list.pack_start(
                _label("No hay temporizadores. Dile a Jugoo (Super+I): «pon un temporizador de cinco minutos».", "reloj-dim"),
                False,
                False,
                12,
            )
            self.timer_list.get_children()[0].set_line_wrap(True)
        for timer in timers:
            paused = timer["ends_at"] is None
            card = _css(Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6), "reloj-card")
            top = Gtk.Box(spacing=6)
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            texts.pack_start(_label(core.timer_title(timer), "reloj-dim"), False, False, 0)
            remaining = _label("", "reloj-mid")
            texts.pack_start(remaining, False, False, 0)
            top.pack_start(texts, True, True, 0)
            ident = timer["id"]
            top.pack_start(
                _icon_button(
                    "media-playback-start-symbolic" if paused else "media-playback-pause-symbolic",
                    lambda i=ident: _later(self.app.timer_toggle, i),
                    "Continuar" if paused else "Pausar",
                ),
                False, False, 0,
            )
            top.pack_start(_icon_button("view-refresh-symbolic", lambda i=ident: _later(self.app.timer_restart, i), "Reiniciar"), False, False, 0)
            top.pack_start(_icon_button("window-close-symbolic", lambda i=ident: _later(self.app.timer_delete, i), "Quitar"), False, False, 0)
            card.pack_start(top, False, False, 0)
            progress = Gtk.ProgressBar()
            card.pack_start(progress, False, False, 0)
            if paused:
                _css(card, "reloj-off")
            self.timer_list.pack_start(card, False, False, 0)
            self._timer_widgets.append((remaining, progress))
        self.timer_list.show_all()

    def _fill_alarms(self, alarms: list[dict]) -> None:
        self._clear(self.alarm_list)
        self._alarm_widgets: list[Gtk.Label] = []
        if not alarms:
            empty = _label("No hay alarmas. Prueba con la voz (Super+I): «pon una alarma a las siete y media».", "reloj-dim")
            empty.set_line_wrap(True)
            self.alarm_list.pack_start(empty, False, False, 12)
        for alarm in alarms:
            card = _css(Gtk.Box(spacing=10), "reloj-card")
            texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            texts.pack_start(_label(core.alarm_label(alarm), "reloj-mid"), False, False, 0)
            if alarm["label"]:
                texts.pack_start(_label(alarm["label"]), False, False, 0)
            next_label = _label("", "reloj-dim")
            texts.pack_start(next_label, False, False, 0)
            card.pack_start(texts, True, True, 0)
            switch = Gtk.Switch(active=alarm["enabled"], valign=Gtk.Align.CENTER)
            ident = alarm["id"]
            switch.connect("notify::active", lambda sw, _p, i=ident: _later(self.app.alarm_enable, i, sw.get_active()))
            card.pack_start(switch, False, False, 0)
            card.pack_start(_icon_button("user-trash-symbolic", lambda i=ident: _later(self.app.alarm_delete, i), "Borrar"), False, False, 0)
            if not alarm["enabled"]:
                _css(card, "reloj-off")
            self.alarm_list.pack_start(card, False, False, 0)
            self._alarm_widgets.append(next_label)
        self.alarm_list.show_all()


class RelojApp(Gio.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APPLICATION_ID, flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.window: RelojWindow | None = None
        self.state = core.load_state()
        self.ringer = Ringer()
        self._held = False
        self._mtime = 0.0
        self._tick_id = 0
        self._tick_ms = 0
        self._ringing_seen: set[tuple[str, float]] = set()
        self._checked_saved = 0.0
        self._checked_at = self.state["checked_at"]

    # --- lifecycle -------------------------------------------------------------

    def do_startup(self) -> None:
        Gio.Application.do_startup(self)
        _install_style()

    def do_command_line(self, command_line: Gio.ApplicationCommandLine) -> int:
        args = list(command_line.get_arguments() or [])[1:]
        self.reload(force=True)
        if args[:1] == ["--mostrar"]:
            tab = args[1] if len(args) > 1 else "-"
            self.show_window(tab)
        self._tick()
        self._sync_hold()
        return 0

    def show_window(self, tab: str = "-") -> None:
        if self.window is None:
            self.window = RelojWindow(self)
            self.window.show_all()
            self.window.refresh(self.state, core.now())
        if tab != "-":
            self.window.show_tab(tab)
        self.window.show()
        self.window.present()
        self._schedule_tick()
        self._sync_hold()

    def window_hidden(self) -> None:
        self._schedule_tick()
        self._sync_hold()

    def _window_visible(self) -> bool:
        return self.window is not None and self.window.get_visible()

    def _sync_hold(self) -> None:
        alive = self._window_visible() or core.needs_background(self.state)
        if alive and not self._held:
            self.hold()
            self._held = True
        elif not alive and self._held:
            self._held = False
            self.release()

    # --- ticking -----------------------------------------------------------------

    def _schedule_tick(self) -> None:
        wanted = FAST_TICK_MS if self._window_visible() else SLOW_TICK_MS
        if self._tick_id and self._tick_ms == wanted:
            return
        if self._tick_id:
            GLib.source_remove(self._tick_id)
        self._tick_ms = wanted
        self._tick_id = GLib.timeout_add(wanted, self._on_tick)

    def _on_tick(self) -> bool:
        self._tick()
        wanted = FAST_TICK_MS if self._window_visible() else SLOW_TICK_MS
        if wanted != self._tick_ms:
            self._tick_id = 0
            self._schedule_tick()
            return False
        return True

    def reload(self, force: bool = False) -> None:
        try:
            mtime = core.state_path().stat().st_mtime
        except OSError:
            mtime = 0.0
        if force or mtime != self._mtime:
            self._mtime = mtime
            self.state = core.load_state()
            if self._checked_at is None:
                self._checked_at = self.state["checked_at"]

    def _tick(self) -> None:
        now = core.now()
        self.reload()
        probe = copy.deepcopy(self.state)
        probe["checked_at"] = self._checked_at
        if core.has_due(probe, now) or core.expire_ringing(probe, now):
            checked = self._checked_at

            def collect(state: core.State) -> None:
                state["checked_at"] = checked
                core.collect_due(state, now)
                core.expire_ringing(state, now)

            self.change(collect)
        elif now - self._checked_saved >= CHECKED_SAVE_SECONDS:
            self._checked_saved = now
            self.change(lambda state: state.__setitem__("checked_at", now))
        self._checked_at = now
        self._update_ringing()
        if self._window_visible():
            self.window.refresh(self.state, now)
        self._sync_hold()
        if not self._tick_id:
            self._schedule_tick()

    def _update_ringing(self) -> None:
        ringing = self.state["ringing"]
        keys = {(item["title"], item["since"]) for item in ringing}
        fresh = [item for item in ringing if (item["title"], item["since"]) not in self._ringing_seen]
        self._ringing_seen = keys
        if fresh:
            for item in fresh:
                kind = "Alarma" if item["kind"] == "alarm" else "Temporizador terminado"
                notify(f"⏰ {kind}", item["title"])
            if not self.ringer.start():
                Gdk.beep()
            self.show_window()
        if ringing:
            self.ringer.poll()
        elif self.ringer.active:
            self.ringer.stop()

    # --- actions (all go through the locked state file) ---------------------------

    def change(self, mutate) -> object:
        self.state, result = core.update_state(mutate)
        try:
            self._mtime = core.state_path().stat().st_mtime
        except OSError:
            pass
        if self.window is not None:
            self.window.refresh(self.state, core.now())
        self._sync_hold()
        if not self.state["ringing"] and self.ringer.active:
            self.ringer.stop()
        return result

    def stop_ringing(self) -> None:
        self.change(core.stop_ringing)

    def snooze(self) -> None:
        self.change(lambda s: core.snooze(s, core.now()))

    def stopwatch_toggle(self) -> None:
        now = core.now()
        self.change(lambda s: core.stopwatch_pause(s, now) if core.stopwatch_running(s) else core.stopwatch_start(s, now))

    def stopwatch_lap(self) -> None:
        self.change(lambda s: core.stopwatch_lap(s, core.now()))

    def stopwatch_reset(self) -> None:
        self.change(lambda s: core.stopwatch_reset(s, core.now()))

    def add_timer(self, seconds: float, label: str) -> None:
        self.change(lambda s: core.add_timer(s, seconds, core.now(), label))

    def _with_timer(self, ident: str, action) -> None:
        def mutate(state: core.State) -> None:
            timer = core.find(state["timers"], ident)
            if timer is not None:
                action(state, timer)

        self.change(mutate)

    def timer_toggle(self, ident: str) -> None:
        now = core.now()
        self._with_timer(
            ident,
            lambda _s, t: core.timer_resume(t, now) if t["ends_at"] is None else core.timer_pause(t, now),
        )

    def timer_restart(self, ident: str) -> None:
        self._with_timer(ident, lambda _s, t: core.timer_restart(t, core.now()))

    def timer_delete(self, ident: str) -> None:
        self._with_timer(ident, lambda s, t: s["timers"].remove(t))

    def add_alarm(self, hour: int, minute: int, label: str, days: list[int]) -> None:
        self.change(lambda s: core.add_alarm(s, hour, minute, label=label, days=days))

    def alarm_enable(self, ident: str, enabled: bool) -> None:
        def mutate(state: core.State) -> None:
            alarm = core.find(state["alarms"], ident)
            if alarm is not None and alarm["enabled"] != enabled:
                alarm["enabled"] = enabled
                alarm["last_fired"] = ""

        self.change(mutate)

    def alarm_delete(self, ident: str) -> None:
        def mutate(state: core.State) -> None:
            alarm = core.find(state["alarms"], ident)
            if alarm is not None:
                state["alarms"].remove(alarm)

        self.change(mutate)


def run(argv: list[str]) -> int:
    return RelojApp().run(argv)
