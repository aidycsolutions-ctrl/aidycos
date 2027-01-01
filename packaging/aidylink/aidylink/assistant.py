"""The phone asks the pet's AI: the same local model and settings Jugoo uses here.

Jugoo runs in its own process, so its code is called in a short-lived one and only
read. What is asked from the phone is never mixed with the PC's own conversation.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

MAX_CHARS = 2000
_TIMEOUT = 190
_MAX_TURNS = 8

_CHILD = r'''
import json, sys, tempfile
from pathlib import Path
from shell.servicios.tareas.vigilancia.config import WatcherConfig
import shutil
config = WatcherConfig.from_shell()
ready = bool(config.ai_enabled and shutil.which(config.ai_binary) and config.model_file().is_file())
if sys.argv[1] == "check":
    print("\n@@" + json.dumps({"ready": ready}))
    raise SystemExit
from shell.servicios.tareas.ask import run_user_ask
from shell.servicios.tareas.chat_memory import ChatTurn, save_chat_memory
asked = json.load(sys.stdin)
said = []
class Box:
    def post_assistant(self, *, body, source="", **_rest):
        said.append((body, source))
with tempfile.TemporaryDirectory() as folder:
    memory = Path(folder) / "chat.json"
    save_chat_memory([ChatTurn(t["role"], t["content"]) for t in asked["history"]], path=memory)
    body = run_user_ask(asked["text"], notifications=Box(), config=config, memory_path=memory)
print("\n@@" + json.dumps({"text": body, "ai": bool(said) and said[-1][1] == "ai"}))
'''


def jugoo_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "jugoo"


async def _run(mode: str, payload: dict[str, Any] | None, timeout: float) -> dict[str, Any]:
    folder = jugoo_dir()
    if not (folder / "shell/servicios/tareas/ask.py").is_file():
        return {}
    # -B: nothing is written inside Jugoo's folder, not even bytecode.
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-B", "-c", _CHILD, mode,
        cwd=folder,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.DEVNULL,
        env={**os.environ, "PYTHONPATH": str(folder)},
    )
    try:
        out, _ = await asyncio.wait_for(
            proc.communicate(json.dumps(payload or {}).encode()), timeout
        )
    except (asyncio.TimeoutError, asyncio.CancelledError):
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
        raise
    _, mark, answer = out.decode("utf-8", "replace").rpartition("\n@@")
    return json.loads(answer) if mark else {}


class Assistant:
    """One question at a time: a modest PC cannot think two."""

    def __init__(self) -> None:
        self.ready = False
        self._busy = False
        self._checked = float("-inf")

    async def check(self) -> bool:
        """Phones reconnect often; the answer hardly ever changes."""
        if time.monotonic() - self._checked < 60:
            return self.ready
        try:
            self.ready = bool((await _run("check", None, 20)).get("ready"))
        except (OSError, ValueError, asyncio.TimeoutError):
            self.ready = False
        self._checked = time.monotonic()
        return self.ready

    async def ask(self, text: str, history: Any = None) -> dict[str, str]:
        text = " ".join(str(text or "").split())
        if not text:
            return {"error": "Escribe algo primero"}
        if len(text) > MAX_CHARS:
            return {"error": "La pregunta es demasiado larga"}
        if self._busy:
            return {"error": "Todavía estoy pensando la respuesta anterior"}
        self._busy = True
        try:
            answer = await _run("ask", {"text": text, "history": clean_history(history)}, _TIMEOUT)
        except asyncio.TimeoutError:
            return {"error": "Tu PC tardó demasiado en pensar"}
        except (OSError, ValueError):
            answer = {}
        finally:
            self._busy = False
        if not answer.get("ai") or not answer.get("text"):
            return {"error": "La IA de tu PC no pudo contestar. Revísala en la configuración de Jugoo"}
        return {"text": str(answer["text"])}


def clean_history(history: Any) -> list[dict[str, str]]:
    turns = []
    for item in history if isinstance(history, list) else []:
        if not isinstance(item, dict):
            continue
        role, content = str(item.get("role") or ""), str(item.get("content") or "").strip()
        if role in {"user", "assistant"} and content:
            turns.append({"role": role, "content": content[:1000]})
    return turns[-_MAX_TURNS:]
