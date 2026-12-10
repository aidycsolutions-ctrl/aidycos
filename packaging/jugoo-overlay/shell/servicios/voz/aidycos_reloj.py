"""Reloj by voice (Super+I): stopwatch, timers and alarms with spoken numbers.

The fixed-phrase catalog cannot hold «temporizador de veinticinco minutos», so
the matcher asks :func:`clock_voice_command` first. It understands what Vosk
writes (numbers as words, no accents after normalising) and turns it into an
``aidyreloj`` command line, run by :func:`run_clock_command`.
"""

from __future__ import annotations

import shutil
import subprocess
from collections.abc import Callable, Sequence
from datetime import datetime

from .phrases import VoiceCommand

TARGET_PREFIX = "reloj:"
KIND = "system"
MAX_SECONDS = 24 * 3600

_UNITS = {
    "cero": 0, "un": 1, "uno": 1, "una": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5,
    "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10, "once": 11, "doce": 12,
    "trece": 13, "catorce": 14, "quince": 15, "dieciseis": 16, "diecisiete": 17,
    "dieciocho": 18, "diecinueve": 19, "veinte": 20, "veintiun": 21, "veintiuno": 21,
    "veintiuna": 21, "veintidos": 22, "veintitres": 23, "veinticuatro": 24,
    "veinticinco": 25, "veintiseis": 26, "veintisiete": 27, "veintiocho": 28,
    "veintinueve": 29,
}
_TENS = {"treinta": 30, "cuarenta": 40, "cincuenta": 50, "sesenta": 60, "setenta": 70, "ochenta": 80, "noventa": 90}
_HUNDRED = {"cien", "ciento"}
_TIME_UNITS = {
    "segundo": 1, "segundos": 1, "seg": 1,
    "minuto": 60, "minutos": 60, "min": 60,
    "hora": 3600, "horas": 3600,
}

_STOPWATCH = {"cronometro", "cronometros", "cronometra", "cronometrar"}
_TIMER = {"temporizador", "temporizadores", "timer"}
_ALARM = {"alarma", "alarmas", "despertador"}
_WAKE = {"despiertame", "despertarme", "levantame"}
_REMIND = {"avisame", "recuerdame", "avisa", "recuerda"}
_CLOSE = {"cierra", "cierre", "cierrame", "cerrar", "cierralo", "cierrala"}
# «para» is also a preposition («alarma para las siete»): see _wants_stop.
_STOP = {
    "parar", "paralo", "parala", "deten", "detener", "detenlo", "detenla", "detente",
    "apaga", "apagar", "apagalo", "apagala", "cancela", "cancelar", "cancelalo", "cancelala",
    "quita", "quitar", "quitalo", "quitala", "borra", "borrar", "borralo", "borrala",
    "elimina", "eliminar", "desactiva", "desactivar", "silencia", "calla", "callate", "stop",
}
_PAUSE = {"para", "parar", "paralo", "pausa", "pausar", "pausalo", "deten", "detener", "detenlo", "frena", "stop", "alto", "apaga"}
_SHOW = {"abre", "abrir", "muestra", "mostrar", "muestrame", "ver", "ensena", "ensename", "cuanto", "cuanta"}
_SNOOZE = {"pospon", "posponer", "posponla", "pospone", "aplaza", "aplazar"}
_RESTART = {"reinicia", "reiniciar", "reinicialo", "reinicio", "reset"}
_ZERO = {"cero", "resetea", "resetear", "limpia", "borra"}

_WEEKDAYS = {
    "lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3, "viernes": 4,
    "sabado": 5, "sabados": 5, "domingo": 6, "domingos": 6,
}

Popen = Callable[..., object]


# --- numbers -----------------------------------------------------------------


def parse_number(tokens: Sequence[str], start: int) -> tuple[int, int] | None:
    """Spoken number at ``tokens[start]`` → (value, next index). 0–199 and digits."""
    if start >= len(tokens):
        return None
    word = tokens[start]
    if word.isdigit():
        return int(word), start + 1
    if word in _HUNDRED:
        rest = parse_number(tokens, start + 1)
        if word == "ciento" and rest is not None and rest[0] < 100:
            return 100 + rest[0], rest[1]
        return 100, start + 1
    if word in _TENS:
        value = _TENS[word]
        if (
            start + 2 < len(tokens)
            and tokens[start + 1] == "y"
            and tokens[start + 2] in _UNITS
            and 1 <= _UNITS[tokens[start + 2]] <= 9
        ):
            return value + _UNITS[tokens[start + 2]], start + 3
        return value, start + 1
    if word in _UNITS:
        return _UNITS[word], start + 1
    return None


def parse_duration(tokens: Sequence[str]) -> int | None:
    """«cinco minutos», «hora y media», «un minuto y treinta segundos» → seconds."""
    total = 0.0
    pending: float | None = None
    last_unit = 0
    found = False
    index = 0
    while index < len(tokens):
        word = tokens[index]
        if word in {"cuarto", "cuartos"} and list(tokens[index + 1 : index + 3]) == ["de", "hora"]:
            total += (pending or 1) * 900
            pending, found, last_unit = None, True, 3600
            index += 3
            continue
        number = parse_number(tokens, index)
        if number is not None:
            pending = float(number[0])
            index = number[1]
            continue
        if word in {"medio", "media"}:
            pending = 0.5
            index += 1
            continue
        unit = _TIME_UNITS.get(word)
        if unit is not None:
            total += (pending if pending is not None else 1) * unit
            pending, found, last_unit = None, True, unit
            tail = list(tokens[index + 1 : index + 3])
            if tail in (["y", "medio"], ["y", "media"]):
                total += unit / 2
                index += 3
                continue
            if tail == ["y", "cuarto"]:
                total += unit / 4
                index += 3
                continue
            index += 1
            continue
        if word != "y":
            if pending is not None and found:
                break  # «… minutos para la pasta»: stop at the first loose word.
            pending = None
        index += 1
    if pending is not None:
        # «una hora y treinta» → minutes; «temporizador de cinco» → minutes.
        total += pending * (last_unit // 60 if found and last_unit >= 60 else 60)
        found = True
    if not found or total <= 0:
        return None
    return int(min(total, MAX_SECONDS))


def is_ambiguous_hour(tokens: Sequence[str]) -> bool:
    """«a las siete» with no «de la mañana/tarde»: could be 7:00 or 19:00."""
    found = _read_time(tokens)
    return found is not None and found[2]


def parse_time_of_day(
    tokens: Sequence[str],
    now: datetime | None = None,
    *,
    prefer_morning: bool = False,
) -> tuple[int, int] | None:
    """«las siete y media», «las ocho menos cuarto de la tarde», «las 18 30» → (h, m).

    An hour from 1 to 11 with no «de la tarde» means whichever comes first
    (7:00 or 19:00), or the morning one when ``prefer_morning`` («despiértame»).
    """
    found = _read_time(tokens)
    if found is None:
        return None
    hour, minute, ambiguous = found
    if ambiguous and not prefer_morning:
        current = now or datetime.now()
        now_minutes = current.hour * 60 + current.minute
        morning = (hour * 60 + minute - now_minutes) % 1440
        evening = ((hour + 12) * 60 + minute - now_minutes) % 1440
        if evening < morning:
            hour += 12
    return hour, minute


def _read_time(tokens: Sequence[str]) -> tuple[int, int, bool] | None:
    """(hour, minute, ambiguous) as spoken; ambiguous = 1–11 without a part of day."""
    if "mediodia" in tokens and not any(parse_number(tokens, i) for i in range(len(tokens))):
        return 12, 0, False
    if "medianoche" in tokens:
        return 0, 0, False
    start = None
    for index, word in enumerate(tokens):
        if word in {"las", "la"} and parse_number(tokens, index + 1) is not None:
            start = index + 1
            break
    if start is None:
        return None
    hour, index = parse_number(tokens, start)  # type: ignore[misc]
    minute = 0
    following = list(tokens[index : index + 2])
    if following[:2] == ["y", "media"]:
        minute, index = 30, index + 2
    elif following[:2] == ["y", "cuarto"]:
        minute, index = 15, index + 2
    elif following[:1] == ["y"] and parse_number(tokens, index + 1) is not None:
        minute, index = parse_number(tokens, index + 1)  # type: ignore[misc]
    elif following[:2] == ["menos", "cuarto"]:
        hour, minute, index = hour - 1, 45, index + 2
    elif following[:1] == ["menos"] and parse_number(tokens, index + 1) is not None:
        less, index = parse_number(tokens, index + 1)  # type: ignore[misc]
        hour, minute = hour - 1, 60 - less
    elif parse_number(tokens, index) is not None:
        minute, index = parse_number(tokens, index)  # type: ignore[misc]
    if hour == -1:
        hour = 23 if minute else 0
    if hour == 24:
        hour = 0
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None

    text = " ".join(tokens[index:])
    if "de la manana" in text or "de la madrugada" in text:
        return (0 if hour == 12 else hour), minute, False
    if "de la tarde" in text or "de la noche" in text:
        if hour == 12 and "noche" in text:
            return 0, minute, False
        return (hour + 12 if hour < 12 else hour), minute, False
    if "del mediodia" in text:
        return (hour + 12 if 1 <= hour < 12 else hour), minute, False
    return hour, minute, 1 <= hour <= 11


def parse_days(tokens: Sequence[str]) -> str:
    text = " ".join(tokens)
    if any(key in text for key in ("todos los dias", "cada dia", "diario", "diaria")):
        return "diario"
    if any(key in text for key in ("lunes a viernes", "entre semana", "laborables", "dias de trabajo")):
        return "laborables"
    if "fin de semana" in text or "fines de semana" in text:
        return "finde"
    days = sorted({_WEEKDAYS[word] for word in tokens if word in _WEEKDAYS})
    if days and any(word in {"los", "cada", "todos"} for word in tokens):
        return ",".join(str(day) for day in days)
    return ""


# --- describing -------------------------------------------------------------


def _plural(count: int, singular: str, plural: str) -> str:
    return f"{count} {singular if count == 1 else plural}"


def describe_duration(seconds: int) -> str:
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    parts = []
    if hours:
        parts.append(_plural(hours, "hora", "horas"))
    if minutes:
        parts.append(_plural(minutes, "minuto", "minutos"))
    if secs or not parts:
        parts.append(_plural(secs, "segundo", "segundos"))
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " y " + parts[-1]


_DAYS_TEXT = {"diario": "todos los días", "laborables": "de lunes a viernes", "finde": "los fines de semana"}


# --- intent ----------------------------------------------------------------


def _command(argv: Sequence[str], confirm: str) -> VoiceCommand:
    target = TARGET_PREFIX + " ".join(argv)
    return VoiceCommand(id=target, phrases=(), kind=KIND, target=target, confirm=confirm)


def _wants_stop(tokens: set[str], has_value: bool) -> bool:
    return bool(tokens & _STOP) or ("para" in tokens and not has_value)


def _stopwatch(tokens: list[str], words: set[str]) -> VoiceCommand:
    if "vuelta" in words:
        return _command(("cronometro", "vuelta"), "Vuelta marcada")
    if words & _RESTART or "de nuevo" in " ".join(tokens) or "otra vez" in " ".join(tokens):
        return _command(("cronometro", "reiniciar"), "Cronómetro desde cero")
    if words & _ZERO:
        return _command(("cronometro", "cero"), "Cronómetro a cero")
    if words & _PAUSE:
        return _command(("cronometro", "pausar"), "Cronómetro en pausa")
    if words & _SHOW:
        return _command(("cronometro", "ver"), "Abriendo el cronómetro")
    return _command(("cronometro", "iniciar"), "Cronómetro en marcha")


def _timer(tokens: list[str], words: set[str], label: str = "") -> VoiceCommand:
    seconds = parse_duration(tokens)
    if _wants_stop(words, seconds is not None):
        return _command(("temporizador", "cancelar"), "Deteniendo el temporizador")
    if seconds is not None:
        argv = ["temporizador", str(seconds)]
        if label:
            argv += ["--nombre", label]
        return _command(argv, f"Temporizador de {describe_duration(seconds)}")
    return _command(("temporizador", "ver"), "Abriendo los temporizadores")


def _alarm(tokens: list[str], words: set[str], now: datetime | None) -> VoiceCommand:
    if words & _SNOOZE or "minutos mas" in " ".join(tokens):
        return _command(("alarma", "posponer"), "Alarma pospuesta 5 minutos")
    morning = bool(words & _WAKE) or "manana" in tokens  # «despiértame», «mañana a las siete»
    when = parse_time_of_day(tokens, now, prefer_morning=morning)
    # «alarma en diez minutos», «despiértame dentro de media hora» → a timer.
    if when is None and ("en" in words or "dentro" in words) and parse_duration(tokens) is not None:
        return _timer(tokens, words - {"para"}, label="Alarma")
    if _wants_stop(words, when is not None):
        if when is not None:
            clock = f"{when[0]:02d}:{when[1]:02d}"
            if is_ambiguous_hour(tokens):  # «quita la de las siete»: 07:00 and 19:00
                return _command(("alarma", "apagar", clock, "--12h"), f"Apagando la alarma de las {when[0] % 12 or 12}:{when[1]:02d}")
            return _command(("alarma", "apagar", clock), f"Apagando la alarma de las {clock}")
        return _command(("alarma", "apagar"), "Apagando la alarma")
    if when is not None:
        clock = f"{when[0]:02d}:{when[1]:02d}"
        days = parse_days(tokens)
        argv = ["alarma", clock] + (["--dias", days] if days else [])
        suffix = ""
        if days:
            suffix = " " + _DAYS_TEXT.get(days, "esos días")
        return _command(argv, f"Alarma a las {clock}{suffix}")
    return _command(("alarma", "ver"), "Abriendo las alarmas")


def clock_voice_command(cleaned: str, now: datetime | None = None) -> VoiceCommand | None:
    """Return a Reloj command for a normalised transcript, or ``None``."""
    try:
        tokens = cleaned.split()
        words = set(tokens)
        if not tokens or words & _CLOSE:
            return None
        text = " ".join(tokens)
        if words & _STOPWATCH:
            return _stopwatch(tokens, words)
        if words & _TIMER or "cuenta regresiva" in text or "cuenta atras" in text:
            return _timer(tokens, words)
        if words & _ALARM or words & _WAKE:
            return _alarm(tokens, words, now)
        if "marca" in words and "vuelta" in words:
            return _command(("cronometro", "vuelta"), "Vuelta marcada")
        if words & _REMIND and ("en" in words or "dentro" in words) and parse_duration(tokens) is not None:
            return _timer(tokens, words - {"para"}, label="Aviso")
    except Exception as error:  # noqa: BLE001 — never break Super+I
        print(f"shell: reloj por voz: {error}", flush=True)
    return None


# --- execution ---------------------------------------------------------------


def clock_argv(target: str) -> list[str]:
    if not target.startswith(TARGET_PREFIX):
        raise RuntimeError(f"no es un comando del reloj: {target}")
    return target[len(TARGET_PREFIX) :].split()


def run_clock_command(target: str, popen: Popen | None = None) -> None:
    """Hand the command to ``aidyreloj``; it may become the long-lived Reloj process."""
    executable = shutil.which("aidyreloj")
    if executable is None:
        raise RuntimeError("falta la app Reloj (aidyreloj); vuelve a instalar el perfil de AidyCOS")
    (popen or subprocess.Popen)(
        [executable, *clock_argv(target)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
