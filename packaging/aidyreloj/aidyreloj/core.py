"""Reloj state: stopwatch, timers and alarms. No GTK.

Everything is stored as wall-clock instants (``time.time()``) in one JSON file,
so a timer keeps counting when the window is closed and the voice assistant
(``aidyreloj temporizador 300``) can change it from another process. Every
change is a locked read-modify-write (:func:`update_state`).
"""

from __future__ import annotations

import copy
import fcntl
import json
import os
import time
import uuid
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

State = dict[str, Any]

# A timer or alarm missed by more than this (machine off, suspended) is dropped
# instead of ringing late.
MISSED_GRACE_SECONDS = 10 * 60
SNOOZE_SECONDS = 5 * 60
# Something ringing unattended stops by itself after this long.
RING_LIMIT_SECONDS = 5 * 60
MAX_TIMER_SECONDS = 24 * 3600
MAX_LAPS = 99
DAY_NAMES = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")
DAY_SHORT = ("L", "M", "X", "J", "V", "S", "D")


def state_path() -> Path:
    data_home = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return data_home / "aidycos" / "reloj.json"


def empty_state() -> State:
    return {
        "stopwatch": {"started_at": None, "elapsed": 0.0, "laps": []},
        "timers": [],
        "alarms": [],
        "ringing": [],
        "checked_at": None,
    }


def _number(value: Any, default: float | None = 0.0) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):  # NaN / inf
        return default
    return number


def clean_state(raw: Any) -> State:
    """Never trust the file: keep only well-formed entries."""
    state = empty_state()
    if not isinstance(raw, dict):
        return state

    watch = raw.get("stopwatch")
    if isinstance(watch, dict):
        laps = [lap for lap in (_number(v, None) for v in watch.get("laps") or []) if lap is not None]
        state["stopwatch"] = {
            "started_at": _number(watch.get("started_at"), None),
            "elapsed": max(0.0, _number(watch.get("elapsed")) or 0.0),
            "laps": laps[-MAX_LAPS:],
        }

    for item in raw.get("timers") or []:
        if not isinstance(item, dict):
            continue
        duration = _number(item.get("duration"), None)
        if not duration or duration <= 0:
            continue
        state["timers"].append(
            {
                "id": str(item.get("id") or uuid.uuid4().hex[:8]),
                "label": str(item.get("label") or "")[:80],
                "duration": duration,
                "ends_at": _number(item.get("ends_at"), None),
                "remaining": max(0.0, _number(item.get("remaining"), duration) or 0.0),
            }
        )

    for item in raw.get("alarms") or []:
        if not isinstance(item, dict):
            continue
        hour = int(_number(item.get("hour"), -1) or 0)
        minute = int(_number(item.get("minute"), -1) or 0)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            continue
        days = sorted({int(d) for d in item.get("days") or [] if str(d).isdigit() and 0 <= int(d) <= 6})
        state["alarms"].append(
            {
                "id": str(item.get("id") or uuid.uuid4().hex[:8]),
                "hour": hour,
                "minute": minute,
                "label": str(item.get("label") or "")[:80],
                "days": days,
                "enabled": bool(item.get("enabled", True)),
                "last_fired": str(item.get("last_fired") or ""),
            }
        )

    for item in raw.get("ringing") or []:
        if isinstance(item, dict) and item.get("kind") in {"timer", "alarm"}:
            state["ringing"].append(
                {
                    "kind": item["kind"],
                    "title": str(item.get("title") or "")[:120],
                    "since": _number(item.get("since")) or 0.0,
                    "alarm_id": str(item.get("alarm_id") or ""),
                }
            )
    state["checked_at"] = _number(raw.get("checked_at"), None)
    return state


def load_state(path: Path | None = None) -> State:
    target = path or state_path()
    try:
        return clean_state(json.loads(target.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return empty_state()


def save_state(state: State, path: Path | None = None) -> None:
    target = path or state_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temporary, target)


def update_state(change: Callable[[State], Any], path: Path | None = None) -> tuple[State, Any]:
    """Locked read-modify-write; returns the saved state and what ``change`` returned."""
    target = path or state_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    lock_path = target.with_suffix(".lock")
    with open(lock_path, "a+", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            state = load_state(target)
            before = copy.deepcopy(state)
            result = change(state)
            if state != before:
                save_state(state, target)
            return state, result
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


# --- Formatting --------------------------------------------------------------


def format_clock(seconds: float, *, tenths: bool = False) -> str:
    """``1:02:03`` / ``02:03`` (``02:03,4`` with tenths) for displays."""
    seconds = max(0.0, seconds)
    whole = int(seconds)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    text = f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes:02d}:{secs:02d}"
    if tenths:
        text += f",{int((seconds - whole) * 10)}"
    return text


def _plural(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def describe_duration(seconds: float) -> str:
    """Spoken-style Spanish: ``1 hora y 30 minutos``, ``45 segundos``."""
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(_plural(hours, "hora", "horas"))
    if minutes:
        parts.append(_plural(minutes, "minuto", "minutos"))
    if secs or not parts:
        parts.append(_plural(secs, "segundo", "segundos"))
    if len(parts) == 1:
        return parts[0]
    return ", ".join(parts[:-1]) + " y " + parts[-1]


def describe_days(days: Iterable[int]) -> str:
    chosen = sorted(set(days))
    if not chosen:
        return "una vez"
    if chosen == list(range(7)):
        return "todos los días"
    if chosen == list(range(5)):
        return "de lunes a viernes"
    if chosen == [5, 6]:
        return "fines de semana"
    return " ".join(DAY_SHORT[day] for day in chosen)


# --- Stopwatch ---------------------------------------------------------------


def stopwatch_elapsed(state: State, now: float) -> float:
    watch = state["stopwatch"]
    started = watch["started_at"]
    running = max(0.0, now - started) if started is not None else 0.0
    return watch["elapsed"] + running


def stopwatch_running(state: State) -> bool:
    return state["stopwatch"]["started_at"] is not None


def stopwatch_start(state: State, now: float) -> str:
    if stopwatch_running(state):
        return "El cronómetro ya está en marcha"
    state["stopwatch"]["started_at"] = now
    return "Cronómetro en marcha"


def stopwatch_pause(state: State, now: float) -> str:
    if not stopwatch_running(state):
        return "El cronómetro ya está parado"
    state["stopwatch"]["elapsed"] = stopwatch_elapsed(state, now)
    state["stopwatch"]["started_at"] = None
    return f"Cronómetro parado en {format_clock(state['stopwatch']['elapsed'])}"


def stopwatch_reset(state: State, now: float, *, keep_running: bool = False) -> str:
    state["stopwatch"] = {"started_at": now if keep_running else None, "elapsed": 0.0, "laps": []}
    return "Cronómetro desde cero" if keep_running else "Cronómetro a cero"


def stopwatch_lap(state: State, now: float) -> str:
    if not stopwatch_running(state):
        return "El cronómetro está parado"
    laps = state["stopwatch"]["laps"]
    laps.append(stopwatch_elapsed(state, now))
    del laps[:-MAX_LAPS]
    return f"Vuelta {len(laps)}"


# --- Timers ------------------------------------------------------------------


def timer_remaining(timer: dict[str, Any], now: float) -> float:
    if timer["ends_at"] is None:
        return timer["remaining"]
    return max(0.0, timer["ends_at"] - now)


def add_timer(state: State, seconds: float, now: float, label: str = "") -> dict[str, Any]:
    seconds = max(1.0, min(float(seconds), MAX_TIMER_SECONDS))
    timer = {
        "id": uuid.uuid4().hex[:8],
        "label": label.strip()[:80],
        "duration": seconds,
        "ends_at": now + seconds,
        "remaining": seconds,
    }
    state["timers"].append(timer)
    return timer


def find(items: list[dict[str, Any]], ident: str) -> dict[str, Any] | None:
    for item in items:
        if item["id"] == ident:
            return item
    return None


def timer_pause(timer: dict[str, Any], now: float) -> None:
    if timer["ends_at"] is not None:
        timer["remaining"] = timer_remaining(timer, now)
        timer["ends_at"] = None


def timer_resume(timer: dict[str, Any], now: float) -> None:
    if timer["ends_at"] is None and timer["remaining"] > 0:
        timer["ends_at"] = now + timer["remaining"]


def timer_restart(timer: dict[str, Any], now: float) -> None:
    timer["remaining"] = timer["duration"]
    timer["ends_at"] = now + timer["duration"]


def timer_title(timer: dict[str, Any]) -> str:
    return timer["label"] or f"Temporizador de {describe_duration(timer['duration'])}"


def cancel_timers(state: State) -> str:
    """Voice «para el temporizador»: silence a ringing one first, else cancel all."""
    if any(item["kind"] == "timer" for item in state["ringing"]):
        state["ringing"] = [item for item in state["ringing"] if item["kind"] != "timer"]
        return "Temporizador detenido"
    count = len(state["timers"])
    state["timers"] = []
    if not count:
        return "No hay temporizadores"
    return "Temporizador cancelado" if count == 1 else f"{count} temporizadores cancelados"


# --- Alarms ------------------------------------------------------------------


def alarm_label(alarm: dict[str, Any]) -> str:
    return f"{alarm['hour']:02d}:{alarm['minute']:02d}"


def alarm_title(alarm: dict[str, Any]) -> str:
    return alarm["label"] or f"Alarma de las {alarm_label(alarm)}"


def add_alarm(
    state: State,
    hour: int,
    minute: int,
    *,
    label: str = "",
    days: Iterable[int] = (),
) -> dict[str, Any]:
    days_list = sorted({int(day) for day in days if 0 <= int(day) <= 6})
    for alarm in state["alarms"]:
        if (alarm["hour"], alarm["minute"], alarm["days"]) == (hour, minute, days_list):
            alarm["enabled"] = True
            alarm["last_fired"] = ""
            if label:
                alarm["label"] = label[:80]
            return alarm
    alarm = {
        "id": uuid.uuid4().hex[:8],
        "hour": int(hour),
        "minute": int(minute),
        "label": label.strip()[:80],
        "days": days_list,
        "enabled": True,
        "last_fired": "",
    }
    state["alarms"].append(alarm)
    state["alarms"].sort(key=lambda item: (item["hour"], item["minute"]))
    return alarm


def next_alarm_time(alarm: dict[str, Any], now: float) -> datetime | None:
    if not alarm["enabled"]:
        return None
    current = datetime.fromtimestamp(now)
    for offset in range(8):
        day = current + timedelta(days=offset)
        candidate = day.replace(hour=alarm["hour"], minute=alarm["minute"], second=0, microsecond=0)
        if candidate.timestamp() <= now:
            continue
        if alarm["days"] and candidate.weekday() not in alarm["days"]:
            continue
        return candidate
    return None


def describe_next(alarm: dict[str, Any], now: float) -> str:
    when = next_alarm_time(alarm, now)
    if when is None:
        return "Desactivada"
    left = when.timestamp() - now
    if left < 60:
        return "Suena en menos de un minuto"
    hours, rest = divmod(int(left) // 60, 60)
    if hours >= 24:
        return f"Suena el {DAY_NAMES[when.weekday()]}"
    parts = []
    if hours:
        parts.append(_plural(hours, "hora", "horas"))
    if rest:
        parts.append(_plural(rest, "minuto", "minutos"))
    return "Suena en " + " y ".join(parts)


def disable_alarms(
    state: State,
    hour: int | None = None,
    minute: int | None = None,
    *,
    twelve_hour: bool = False,
) -> str:
    """Voice «apaga la alarma»: silence a ringing one first, else switch alarms off."""
    if any(item["kind"] == "alarm" for item in state["ringing"]):
        state["ringing"] = [item for item in state["ringing"] if item["kind"] != "alarm"]
        return "Alarma apagada"
    changed = 0
    for alarm in state["alarms"]:
        if hour is not None:
            hours = {hour % 12, hour % 12 + 12} if twelve_hour else {hour}
            if alarm["hour"] not in hours or alarm["minute"] != (minute or 0):
                continue
        if alarm["enabled"]:
            alarm["enabled"] = False
            changed += 1
    if not changed:
        return "No hay alarmas activas" if hour is None else f"No hay alarma a las {hour:02d}:{minute or 0:02d}"
    return "Alarma desactivada" if changed == 1 else f"{changed} alarmas desactivadas"


def stop_ringing(state: State) -> str:
    if not state["ringing"]:
        return "No suena nada"
    state["ringing"] = []
    return "Silenciado"


def snooze(state: State, now: float, seconds: float = SNOOZE_SECONDS) -> str:
    alarms = [item for item in state["ringing"] if item["kind"] == "alarm"]
    if not alarms:
        return "No hay ninguna alarma sonando"
    state["ringing"] = [item for item in state["ringing"] if item["kind"] != "alarm"]
    for item in alarms:
        add_timer(state, seconds, now, label=f"{item['title']} (pospuesta)")
    return f"Alarma pospuesta {describe_duration(seconds)}"


# --- What is due ---------------------------------------------------------------


def _minute_key(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M")


def collect_due(state: State, now: float) -> list[dict[str, Any]]:
    """Move finished timers and due alarms to ``state["ringing"]``; return the new ones."""
    rung: list[dict[str, Any]] = []
    keep: list[dict[str, Any]] = []
    for timer in state["timers"]:
        ends = timer["ends_at"]
        if ends is None or ends > now:
            keep.append(timer)
            continue
        if now - ends <= MISSED_GRACE_SECONDS:
            rung.append({"kind": "timer", "title": timer_title(timer), "since": now, "alarm_id": ""})
    state["timers"] = keep

    since = state.get("checked_at")
    if since is None or since > now:
        since = now - 1
    since = max(since, now - MISSED_GRACE_SECONDS)
    for alarm in state["alarms"]:
        if not alarm["enabled"]:
            continue
        occurrence = next_alarm_time(alarm, since)
        if occurrence is None or occurrence.timestamp() > now:
            continue
        key = _minute_key(occurrence)
        if alarm["last_fired"] == key:
            continue
        alarm["last_fired"] = key
        if not alarm["days"]:
            alarm["enabled"] = False
        rung.append({"kind": "alarm", "title": alarm_title(alarm), "since": now, "alarm_id": alarm["id"]})
    state["checked_at"] = now
    state["ringing"].extend(rung)
    return rung


def expire_ringing(state: State, now: float, limit: float = RING_LIMIT_SECONDS) -> bool:
    kept = [item for item in state["ringing"] if now - item["since"] < limit]
    changed = len(kept) != len(state["ringing"])
    state["ringing"] = kept
    return changed


def has_due(state: State, now: float) -> bool:
    """Would :func:`collect_due` change anything? (Checked every tick, no write.)"""
    probe = copy.deepcopy(state)
    return bool(collect_due(probe, now)) or len(probe["timers"]) != len(state["timers"])


def needs_background(state: State) -> bool:
    """True while something can still ring: keep the process alive."""
    return bool(
        state["ringing"]
        or any(timer["ends_at"] is not None for timer in state["timers"])
        or any(alarm["enabled"] for alarm in state["alarms"])
    )


def now() -> float:
    return time.time()
