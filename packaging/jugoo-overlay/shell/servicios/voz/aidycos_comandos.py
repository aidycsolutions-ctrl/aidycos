"""AidyCOS voice commands on top of Jugoo's push-to-talk (Super+I).

Adds to the built-in catalog:

* «abre X» / «cierra X» for every installed application (.desktop files);
* the Wi-Fi and Bluetooth panels of the bar;
* system volume: up, down, mute, unmute and fixed levels («volumen al cuarenta»);
* «cierra la ventana» for the focused window;
* Reloj: stopwatch, timers and alarms with spoken numbers (``aidycos_reloj``);
* AidyCOS targets for the built-ins (Firefox ESR, AidyCExplorer);
* Spanish names for the AidyC apps («abre el chat»): Vosk only writes words of
  its Spanish dictionary, so it can never hear «AidyChat» or «AidyShip»;
* phrases taught with ``aidycos-voz-aprender`` (what Vosk hears when the user
  says the brand name, e.g. «habrá sí» for «abre AidyC»).

Commands of kind ``"system"`` are executed by :func:`run_system_voice_command`.
Closing is always the polite Hyprland close (like the title-bar ✕), so apps can
still ask to save.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from collections.abc import Callable, Iterable, Sequence
from typing import Any

from .normalize import normalize_voice_text
from .phrases import VoiceCommand, builtin_voice_commands

SYSTEM_KIND = "system"
CLOSE_ID_PREFIX = "cerrar:"
VOLUME_STEP_PERCENT = 10

# Words Vosk writes for the levels people actually say. Digits are kept too.
VOLUME_LEVELS: dict[int, tuple[str, ...]] = {
    10: ("diez",),
    20: ("veinte",),
    30: ("treinta",),
    40: ("cuarenta",),
    50: ("cincuenta", "la mitad", "medio"),
    60: ("sesenta",),
    70: ("setenta",),
    80: ("ochenta",),
    90: ("noventa",),
    100: ("cien", "ciento", "el maximo", "maximo", "tope"),
}
LOW_VOLUME_WORDS = ("el minimo", "minimo")

# Desktop id (casefold) → how people call the app with words Vosk knows.
AIDYC_SPOKEN_NAMES: dict[str, tuple[str, ...]] = {
    "aidyc": ("el sistema", "el sistema de gestion", "la gestion"),
    "aidychat": ("el chat", "la mensajeria"),
    "aidyship": ("el publicador", "git", "github"),
    "aidyshare": ("el respaldo", "la copia de seguridad", "las copias de seguridad"),
    "aidypaint": ("paint", "el paint", "el dibujo", "pintar", "el editor de dibujo"),
    "aidycexplorer": ("el explorador", "explorador de archivos", "los archivos"),
    "aidycalc": ("la calculadora",),
    "aidynotas": ("el bloc de notas", "bloc de notas", "las notas", "notas"),
    "aidycai": ("la inteligencia artificial", "la inteligencia"),
    "aidyc-slides": ("las diapositivas", "diapositivas", "las presentaciones"),
    "aidyc-studio": ("el estudio", "studio", "el editor de videos"),
}
LOW_VOLUME_PERCENT = 10

# «cierra …» commands only match when one of these was heard, and nothing else
# does: a misheard «abre …» never closes an app, «cierra …» never opens one.
_CLOSE_VERBS = frozenset({"cierra", "cierre", "cierrame", "cerrar", "cierralo", "cierrala"})
_OPEN_VERBS = ("abre ", "abrir ")

Runner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]


def _command(
    ident: str,
    phrases: Iterable[str],
    target: str,
    confirm: str,
    kind: str = SYSTEM_KIND,
) -> VoiceCommand:
    unique: list[str] = []
    for phrase in phrases:
        if phrase and phrase not in unique:
            unique.append(phrase)
    return VoiceCommand(id=ident, phrases=tuple(unique), kind=kind, target=target, confirm=confirm)


# --- Catalog -----------------------------------------------------------------


def panel_voice_commands() -> tuple[VoiceCommand, ...]:
    wifi_words = ("wifi", "wi fi", "guifi", "guai fai", "wai fai", "internet")
    wifi_phrases: list[str] = []
    for word in wifi_words:
        wifi_phrases += [
            f"muestra las redes {word}",
            f"muestra el {word}",
            f"abre el {word}",
            f"abre las redes {word}",
            f"redes {word}",
            f"conectar al {word}",
        ]
    wifi_phrases += ["muestra las redes", "abre las redes", "que redes hay", "abre la red"]

    bt_words = ("bluetooth", "blutu", "blu tu", "bluetut", "blutut")
    bt_phrases: list[str] = []
    for word in bt_words:
        bt_phrases += [
            f"muestra el {word}",
            f"abre el {word}",
            f"abre {word}",
            f"dispositivos {word}",
            f"muestra los dispositivos {word}",
        ]
    return (
        _command("panel:wifi", wifi_phrases, "panel:wifi", "Mostrando las redes Wi-Fi"),
        _command("panel:bluetooth", bt_phrases, "panel:bluetooth", "Mostrando Bluetooth"),
    )


def volume_voice_commands() -> tuple[VoiceCommand, ...]:
    commands = [
        _command(
            "volumen:subir",
            (
                "sube el volumen",
                "subir volumen",
                "sube volumen",
                "subele al volumen",
                "subele",
                "mas volumen",
                "mas alto",
            ),
            "volume:up",
            "Subiendo el volumen",
        ),
        _command(
            "volumen:bajar",
            (
                "baja el volumen",
                "bajar volumen",
                "baja volumen",
                "bajale al volumen",
                "bajale",
                "menos volumen",
                "mas bajo",
            ),
            "volume:down",
            "Bajando el volumen",
        ),
        _command(
            "volumen:silenciar",
            (
                "silencia",
                "silenciar",
                "silencio",
                "silencia el sonido",
                "quita el sonido",
                "quita el volumen",
                "sin sonido",
                "mutea",
            ),
            "volume:mute",
            "Sonido silenciado",
        ),
        _command(
            "volumen:activar",
            (
                "quita el silencio",
                "activa el sonido",
                "pon el sonido",
                "activa el volumen",
                "con sonido",
                "desmutea",
            ),
            "volume:unmute",
            "Sonido activado",
        ),
    ]
    levels = dict(VOLUME_LEVELS)
    levels[LOW_VOLUME_PERCENT] = levels.get(LOW_VOLUME_PERCENT, ()) + LOW_VOLUME_WORDS
    for percent, words in sorted(levels.items()):
        phrases: list[str] = []
        for word in (*words, str(percent)):
            phrases += [f"volumen al {word}", f"volumen a {word}", f"volumen en {word}"]
        commands.append(
            _command(
                f"volumen:{percent}",
                phrases,
                f"volume:set:{percent}",
                f"Volumen al {percent} %",
            )
        )
    return tuple(commands)


def window_voice_commands() -> tuple[VoiceCommand, ...]:
    return (
        _command(
            f"{CLOSE_ID_PREFIX}ventana",
            (
                "cierra la ventana",
                "cierra esta ventana",
                "cerrar ventana",
                "cerrar la ventana",
                "cierra esto",
                "cierralo",
                "cierrala",
                "cierra la aplicacion",
                "cierra esta aplicacion",
            ),
            "window:close-active",
            "Cerrando la ventana",
        ),
    )


def _builtin_by_id() -> dict[str, VoiceCommand]:
    return {command.id: command for command in builtin_voice_commands()}


def _first_installed(candidates: Sequence[str], installed: set[str]) -> str:
    for candidate in candidates:
        if candidate in installed:
            return candidate
    return ""


def builtin_overrides(apps: Sequence[Any]) -> tuple[VoiceCommand, ...]:
    """Point Jugoo's built-ins at what AidyCOS installs and add Spanish variants."""
    builtins = _builtin_by_id()
    installed = {str(getattr(app, "id", "")) for app in apps}
    result: list[VoiceCommand] = []

    browser = builtins.get("app:firefox")
    browser_id = _first_installed(("firefox", "firefox-esr"), installed)
    if browser is not None and browser_id and browser_id != browser.target:
        result.append(_command(browser.id, browser.phrases, browser_id, browser.confirm, "app"))

    files = builtins.get("app:files")
    files_id = _first_installed(("aidycexplorer", "nemo"), installed)
    if files is not None and files_id:
        result.append(
            _command(
                files.id,
                (
                    *files.phrases,
                    "abre el explorador",
                    "abre explorador",
                    "abre el explorador de archivos",
                    "abre mis archivos",
                    "abre mis documentos",
                ),
                files_id,
                "Abriendo el explorador de archivos",
                "app",
            )
        )

    notifications = builtins.get("action:notifications")
    if notifications is not None:
        result.append(
            _command(
                notifications.id,
                (
                    *notifications.phrases,
                    "muestra las notificaciones",
                    "muestra los mensajes",
                    "muestra mis mensajes",
                    "abre los mensajes",
                    "ver mensajes",
                    "mis mensajes",
                    "tengo mensajes",
                ),
                notifications.target,
                notifications.confirm,
                "action",
            )
        )
    return tuple(result)


def spoken_aliases(commands: Iterable[VoiceCommand]) -> dict[str, tuple[str, ...]]:
    """App id → what people call it in «abre …» built-ins («el navegador»)."""
    aliases: dict[str, list[str]] = {}
    for command in commands:
        if command.kind != "app":
            continue
        for phrase in command.normalized_phrases:
            for verb in _OPEN_VERBS:
                if phrase.startswith(verb):
                    words = aliases.setdefault(command.target, [])
                    alias = phrase[len(verb) :].strip()
                    if alias and alias not in words:
                        words.append(alias)
    return {key: tuple(value) for key, value in aliases.items()}


def desktop_app_voice_commands(
    apps: Sequence[Any],
    aliases: dict[str, tuple[str, ...]] | None = None,
) -> tuple[VoiceCommand, ...]:
    """«abre X» and «cierra X» for each visible .desktop application."""
    result: list[VoiceCommand] = []
    used_generic: set[str] = set()
    for app in apps:
        ident = str(getattr(app, "id", "") or "").strip()
        name = str(getattr(app, "name", "") or "").strip() or ident
        spoken = normalize_voice_text(name)
        if not ident or len(spoken) < 3:
            continue
        names = [spoken]
        generic = normalize_voice_text(str(getattr(app, "generic_name", "") or ""))
        if len(generic) >= 3 and generic not in used_generic and generic != spoken:
            used_generic.add(generic)
            names.append(generic)
        id_word = normalize_voice_text(ident.rsplit(".", 1)[-1].replace("-", " "))
        if len(id_word) >= 3 and id_word not in names:
            names.append(id_word)
        for word in AIDYC_SPOKEN_NAMES.get(ident.casefold(), ()):
            word = normalize_voice_text(word)
            if word and word not in names:
                names.append(word)

        open_phrases: list[str] = []
        close_phrases: list[str] = []
        for word in names:
            open_phrases += [f"abre {word}", f"abrir {word}"]
            close_phrases += [f"cierra {word}", f"cerrar {word}"]
        for word in (aliases or {}).get(ident, ()):
            close_phrases += [f"cierra {word}", f"cerrar {word}"]
        result.append(_command(f"desktop:{ident}", open_phrases, ident, f"Abriendo {name}", "app"))
        result.append(
            _command(
                f"{CLOSE_ID_PREFIX}{ident}",
                close_phrases,
                f"app:close:{ident}",
                f"Cerrando {name}",
            )
        )
    return tuple(result)


# --- Phrases taught by the user (aidycos-voz-aprender) -----------------------


def learned_aliases_path() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "aidycos" / "voz-alias.json"


def load_learned_aliases(path: Path | None = None) -> dict[str, str]:
    """Normalized heard phrase → desktop id. Unreadable files count as empty."""
    source = path or learned_aliases_path()
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    phrases = data.get("frases") if isinstance(data, dict) else None
    if not isinstance(phrases, dict):
        return {}
    return {
        normalize_voice_text(str(heard)): str(app_id)
        for heard, app_id in phrases.items()
        if normalize_voice_text(str(heard)) and str(app_id).strip()
    }


def _write_learned_aliases(aliases: dict[str, str], path: Path | None = None) -> None:
    target = path or learned_aliases_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(".tmp")
    temporary.write_text(
        json.dumps({"version": 1, "frases": dict(sorted(aliases.items()))}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    temporary.replace(target)


def save_learned_alias(heard: str, app_id: str, path: Path | None = None) -> str:
    phrase = normalize_voice_text(heard)
    if not phrase:
        raise ValueError("la frase está vacía")
    aliases = load_learned_aliases(path)
    aliases[phrase] = app_id
    _write_learned_aliases(aliases, path)
    return phrase


def forget_learned_alias(heard: str, path: Path | None = None) -> bool:
    aliases = load_learned_aliases(path)
    if aliases.pop(normalize_voice_text(heard), None) is None:
        return False
    _write_learned_aliases(aliases, path)
    return True


def learned_voice_commands(
    apps: Sequence[Any],
    aliases: dict[str, str] | None = None,
) -> tuple[VoiceCommand, ...]:
    by_id = {str(getattr(app, "id", "")): app for app in apps}
    learned = aliases if aliases is not None else load_learned_aliases()
    grouped: dict[str, list[str]] = {}
    for phrase, app_id in learned.items():
        if app_id in by_id:
            grouped.setdefault(app_id, []).append(phrase)
    return tuple(
        _command(
            f"aprendido:{app_id}",
            phrases,
            app_id,
            f"Abriendo {getattr(by_id[app_id], 'name', '') or app_id}",
            "app",
        )
        for app_id, phrases in grouped.items()
    )


def scan_installed_apps() -> tuple[Any, ...]:
    from ..aplicaciones.desktop import scan_desktop_applications

    return tuple(scan_desktop_applications())


def aidycos_voice_commands(apps: Sequence[Any] | None = None) -> tuple[VoiceCommand, ...]:
    installed = tuple(apps) if apps is not None else scan_installed_apps()
    overrides = builtin_overrides(installed)
    resolved = {command.id: command for command in builtin_voice_commands()}
    resolved.update({command.id: command for command in overrides})
    return (
        # First: an exact taught phrase wins ties against everything else.
        *learned_voice_commands(installed),
        *overrides,
        *panel_voice_commands(),
        *volume_voice_commands(),
        *window_voice_commands(),
        *desktop_app_voice_commands(installed, spoken_aliases(resolved.values())),
    )


def aidycos_voice_commands_safe() -> tuple[VoiceCommand, ...]:
    """Never let a bad .desktop file break Super+I."""
    try:
        return aidycos_voice_commands()
    except Exception as error:  # noqa: BLE001
        print(f"shell: comandos de voz AidyCOS: {error}", flush=True)
        return ()


def command_allowed(command: VoiceCommand, transcript: str) -> bool:
    """Gate for the matcher: «cierra …» heard ⇔ only closing commands compete."""
    heard_close = any(token in _CLOSE_VERBS for token in transcript.split())
    return command.id.startswith(CLOSE_ID_PREFIX) == heard_close


# --- Execution ---------------------------------------------------------------


def _default_runner(argv: Sequence[str]) -> "subprocess.CompletedProcess[str]":
    return subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        timeout=4,
        check=False,
    )


def _run_first(runner: Runner, attempts: Sequence[Sequence[str]]) -> None:
    errors: list[str] = []
    for argv in attempts:
        if shutil.which(argv[0]) is None:
            errors.append(f"falta {argv[0]}")
            continue
        try:
            done = runner(argv)
        except (OSError, subprocess.SubprocessError) as error:
            errors.append(str(error))
            continue
        if done.returncode == 0:
            return
        errors.append((done.stderr or done.stdout or f"{argv[0]} falló").strip())
    raise RuntimeError("; ".join(errors) or "no hay herramienta de audio")


def volume_attempts(action: str) -> tuple[tuple[tuple[str, ...], ...], ...]:
    """Commands per step (wpctl first, pactl fallback). Each step must succeed."""
    step = VOLUME_STEP_PERCENT
    if action == "up":
        return (
            (("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"), ("pactl", "set-sink-mute", "@DEFAULT_SINK@", "0")),
            (
                ("wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", f"{step}%+"),
                ("pactl", "set-sink-volume", "@DEFAULT_SINK@", f"+{step}%"),
            ),
        )
    if action == "down":
        return (
            (
                ("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{step}%-"),
                ("pactl", "set-sink-volume", "@DEFAULT_SINK@", f"-{step}%"),
            ),
        )
    if action in {"mute", "unmute"}:
        flag = "1" if action == "mute" else "0"
        return (
            (("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", flag), ("pactl", "set-sink-mute", "@DEFAULT_SINK@", flag)),
        )
    if action.startswith("set:"):
        percent = max(0, min(100, int(action.split(":", 1)[1])))
        return (
            (("wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"), ("pactl", "set-sink-mute", "@DEFAULT_SINK@", "0")),
            (
                ("wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", f"{percent / 100:.2f}"),
                ("pactl", "set-sink-volume", "@DEFAULT_SINK@", f"{percent}%"),
            ),
        )
    raise RuntimeError(f"acción de volumen desconocida: {action}")


def set_volume(action: str, runner: Runner = _default_runner) -> None:
    for step in volume_attempts(action):
        _run_first(runner, step)


def _hyprctl(runner: Runner, *args: str) -> str:
    if shutil.which("hyprctl") is None:
        raise RuntimeError("falta hyprctl (¿la sesión es Hyprland?)")
    done = runner(("hyprctl", *args))
    if done.returncode != 0:
        raise RuntimeError((done.stderr or done.stdout or "hyprctl falló").strip())
    return done.stdout or ""


def close_active_window(runner: Runner = _default_runner) -> None:
    _hyprctl(runner, "dispatch", "killactive")


def windows_from_clients(payload: str) -> tuple[Any, ...]:
    from ...models import Window

    try:
        clients = json.loads(payload or "[]")
    except json.JSONDecodeError:
        return ()
    windows: list[Any] = []
    for client in clients if isinstance(clients, list) else ():
        if not isinstance(client, dict) or not client.get("mapped", True):
            continue
        app_class = str(client.get("class") or client.get("initialClass") or "")
        windows.append(
            Window(
                address=str(client.get("address") or ""),
                app_class=app_class,
                title=str(client.get("title") or ""),
                workspace_id=int((client.get("workspace") or {}).get("id") or 0),
                pid=client.get("pid"),
            )
        )
    return tuple(windows)


def close_application(app: Any, runner: Runner = _default_runner) -> int:
    """Politely close every window of ``app``; return how many were closed."""
    from ...models import windows_for_application

    windows = windows_from_clients(_hyprctl(runner, "-j", "clients"))
    matching = [window for window in windows_for_application(app, windows) if window.address]
    if not matching:
        raise RuntimeError(f"{app.name} no tiene ventanas abiertas")
    for window in matching:
        _hyprctl(runner, "dispatch", "closewindow", f"address:{window.address}")
    return len(matching)


def _open_panel(shell: Any, name: str) -> None:
    controller = getattr(shell, "control_center_controller", None)
    if controller is None:
        raise RuntimeError("la barra no tiene centro de control")
    opener = getattr(controller, f"open_{name}_panel", None) or getattr(
        controller, f"toggle_{name}_panel", None
    )
    if opener is None:
        raise RuntimeError(f"esta versión de la barra no tiene panel {name}")
    opener()


def _find_app(shell: Any, app_id: str) -> Any:
    applications = getattr(shell, "applications", None)
    snapshot = getattr(applications, "snapshot", None)
    app = snapshot.app_by_id(app_id) if snapshot is not None else None
    if app is None:
        for candidate in scan_installed_apps():
            if candidate.id == app_id:
                return candidate
        raise RuntimeError(f"no encuentro la aplicación {app_id}")
    return app


def run_system_voice_command(target: str, shell: Any, runner: Runner = _default_runner) -> None:
    """Execute a ``kind="system"`` voice command (GTK main thread)."""
    if target == "panel:wifi":
        _open_panel(shell, "network")
    elif target == "panel:bluetooth":
        _open_panel(shell, "bluetooth")
    elif target.startswith("volume:"):
        set_volume(target.split(":", 1)[1], runner)
    elif target == "window:close-active":
        close_active_window(runner)
    elif target.startswith("app:close:"):
        close_application(_find_app(shell, target.split(":", 2)[2]), runner)
    elif target.startswith("reloj:"):
        from .aidycos_reloj import run_clock_command

        run_clock_command(target)
    else:
        raise RuntimeError(f"comando de voz desconocido: {target}")
