"""aidyreloj CLI: the voice assistant and the dock both come through here.

Every command changes the shared state file first (so it works even if the
window never opens), then hands over to the running Reloj process, starting it
when needed: only that process rings.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Callable

from . import __version__, core

TABS = ("alarmas", "cronometro", "temporizador")
_DURATION_PART = re.compile(r"(\d+(?:[.,]\d+)?)\s*(h|hora|horas|m|min|minuto|minutos|s|seg|segundo|segundos)?")


def parse_duration(text: str) -> float:
    """``300``, ``5m``, ``1h30m``, ``90s``, ``10:00``, ``1:30:00`` → seconds."""
    raw = text.strip().lower().replace(" ", "")
    if not raw:
        raise ValueError("duración vacía")
    if ":" in raw:
        pieces = raw.split(":")
        if len(pieces) > 3 or not all(piece.isdigit() for piece in pieces):
            raise ValueError(f"duración no válida: {text}")
        seconds = 0
        for piece in pieces:
            seconds = seconds * 60 + int(piece)
        total = float(seconds)
    else:
        total = 0.0
        position = 0
        while position < len(raw):
            found = _DURATION_PART.match(raw, position)
            if not found or found.end() == position:
                raise ValueError(f"duración no válida: {text}")
            value = float(found.group(1).replace(",", "."))
            unit = (found.group(2) or "s")[0]
            total += value * {"h": 3600, "m": 60, "s": 1}[unit]
            position = found.end()
    if total <= 0:
        raise ValueError("la duración debe ser mayor que cero")
    return min(total, core.MAX_TIMER_SECONDS)


def parse_time(text: str) -> tuple[int, int]:
    found = re.fullmatch(r"(\d{1,2})(?:[:.h](\d{2}))?", text.strip().lower())
    if not found:
        raise ValueError(f"hora no válida: {text} (usa HH:MM)")
    hour, minute = int(found.group(1)), int(found.group(2) or 0)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"hora no válida: {text}")
    return hour, minute


def parse_days(text: str | None) -> list[int]:
    if not text:
        return []
    named = {"diario": range(7), "laborables": range(5), "finde": (5, 6)}
    if text in named:
        return list(named[text])
    days = []
    for piece in text.split(","):
        if not piece.strip().isdigit() or not 0 <= int(piece) <= 6:
            raise ValueError("días: números 0 (lunes) a 6 (domingo) separados por comas")
        days.append(int(piece))
    return sorted(set(days))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aidyreloj", description="Reloj de AidyCOS: alarmas, cronómetro y temporizador")
    parser.add_argument("--version", action="version", version=f"aidyreloj {__version__}")
    parser.add_argument("--sin-ventana", action="store_true", help="No mostrar la ventana")
    sub = parser.add_subparsers(dest="cmd")

    ui = sub.add_parser("ui", help="Abrir la ventana")
    ui.add_argument("--pestana", choices=TABS, default=None)

    watch = sub.add_parser("cronometro", help="Cronómetro")
    watch.add_argument("accion", nargs="?", default="ver", choices=("iniciar", "pausar", "reiniciar", "cero", "vuelta", "ver"))

    timer = sub.add_parser("temporizador", help="Temporizador: duración (5m, 1h30m, 90) o cancelar/ver")
    timer.add_argument("duracion", nargs="?", default="ver")
    timer.add_argument("--nombre", default="")

    alarm = sub.add_parser("alarma", help="Alarma: HH:MM, apagar [HH:MM], posponer o ver")
    alarm.add_argument("hora", nargs="?", default="ver")
    alarm.add_argument("extra", nargs="?", default=None)
    alarm.add_argument("--nombre", default="")
    alarm.add_argument("--12h", dest="doce_horas", action="store_true", help="Con apagar HH:MM: también la misma hora +12 h")
    alarm.add_argument("--dias", default=None, help="0=lunes … 6=domingo, p. ej. 0,1,2,3,4; o diario/laborables/finde")

    sub.add_parser("silenciar", help="Parar lo que esté sonando")
    sub.add_parser("fondo", help="Vigilar alarmas en segundo plano (inicio de sesión)")
    sub.add_parser("estado", help="Mostrar el estado")
    return parser


def apply_command(args: argparse.Namespace, now: float) -> tuple[Callable[[core.State], str] | None, str]:
    """Return (state change, tab to show). Raises ValueError for bad input."""
    if args.cmd == "cronometro":
        actions = {
            "iniciar": lambda s: core.stopwatch_start(s, now),
            "pausar": lambda s: core.stopwatch_pause(s, now),
            "reiniciar": lambda s: core.stopwatch_reset(s, now, keep_running=True),
            "cero": lambda s: core.stopwatch_reset(s, now),
            "vuelta": lambda s: core.stopwatch_lap(s, now),
        }
        return actions.get(args.accion), "cronometro"

    if args.cmd == "temporizador":
        if args.duracion == "ver":
            return None, "temporizador"
        if args.duracion in {"cancelar", "parar"}:
            return core.cancel_timers, "temporizador"
        seconds = parse_duration(args.duracion)
        label = args.nombre

        def start(state: core.State) -> str:
            timer = core.add_timer(state, seconds, now, label)
            return f"{core.timer_title(timer)} en marcha"

        return start, "temporizador"

    if args.cmd == "alarma":
        if args.hora == "ver":
            return None, "alarmas"
        if args.hora == "posponer":
            return (lambda s: core.snooze(s, now)), "alarmas"
        if args.hora in {"apagar", "cancelar"}:
            if args.extra:
                hour, minute = parse_time(args.extra)
                either = args.doce_horas
                return (lambda s: core.disable_alarms(s, hour, minute, twelve_hour=either)), "alarmas"
            return core.disable_alarms, "alarmas"
        hour, minute = parse_time(args.hora)
        days = parse_days(args.dias)
        label = args.nombre

        def add(state: core.State) -> str:
            alarm = core.add_alarm(state, hour, minute, label=label, days=days)
            return f"Alarma a las {core.alarm_label(alarm)} ({core.describe_days(alarm['days'])}). {core.describe_next(alarm, now)}"

        return add, "alarmas"

    if args.cmd == "silenciar":
        return core.stop_ringing, ""
    return None, getattr(args, "pestana", None) or ""


def print_state(state: core.State, now: float) -> None:
    watch = "en marcha" if core.stopwatch_running(state) else "parado"
    print(f"Cronómetro: {core.format_clock(core.stopwatch_elapsed(state, now))} ({watch})")
    for timer in state["timers"]:
        paused = " (en pausa)" if timer["ends_at"] is None else ""
        print(f"Temporizador: {core.timer_title(timer)} — faltan {core.format_clock(core.timer_remaining(timer, now))}{paused}")
    for alarm in state["alarms"]:
        print(f"Alarma {core.alarm_label(alarm)} {core.describe_days(alarm['days'])}: {core.describe_next(alarm, now)}")
    for item in state["ringing"]:
        print(f"Sonando: {item['title']}")


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    args = build_parser().parse_args(argv)
    now = core.now()

    if args.cmd == "estado":
        print_state(core.load_state(), now)
        return 0

    try:
        change, tab = apply_command(args, now)
    except ValueError as error:
        print(f"aidyreloj: {error}", file=sys.stderr, flush=True)
        return 2
    state = core.load_state()
    if change is not None:
        state, message = core.update_state(change)
        print(message, flush=True)

    background = args.cmd in {"fondo", "silenciar"} or args.sin_ventana
    if background and not core.needs_background(state):
        return 0  # Nothing can ring: do not keep a process (and GTK) in memory.

    from .app import run

    forwarded = ["aidyreloj", "--fondo"] if background else ["aidyreloj", "--mostrar", tab or "-"]
    return run(forwarded)
