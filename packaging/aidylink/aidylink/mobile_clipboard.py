"""Portapapeles compartido con el teléfono (Wayland, wl-clipboard).

Solo vigila mientras haya un teléfono conectado que lo haya pedido, y espera
avisos del compositor: no consulta en bucle. Lo que un gestor de contraseñas
marca como secreto no sale del PC.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
from typing import Awaitable, Callable

LOGGER = logging.getLogger(__name__)

MAX_CHARS = 100_000
SECRET_HINT = "x-kde-passwordmanagerhint"
_TEXT_TYPES = {"text/plain", "text/plain;charset=utf-8", "utf8_string", "text", "string"}


def shareable(types: list[str]) -> bool:
    names = {t.strip().lower() for t in types}
    if SECRET_HINT in names:
        return False
    # Copiar archivos ofrece también sus rutas como texto: no es un texto útil.
    if "text/uri-list" in names or "x-special/gnome-copied-files" in names:
        return False
    return bool(names & _TEXT_TYPES)


async def _read(*args: str) -> bytes:
    proc = await asyncio.create_subprocess_exec(
        "wl-paste", *args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=3.0)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        return b""
    return out if proc.returncode == 0 else b""


class ClipboardBridge:
    def __init__(self, on_text: Callable[[str], Awaitable[None]]) -> None:
        self._on_text = on_text
        self._task: asyncio.Task | None = None
        self._last = ""

    @property
    def available(self) -> bool:
        return bool(shutil.which("wl-copy") and shutil.which("wl-paste"))

    async def write(self, text: str) -> bool:
        """Pone en el PC lo que llegó del teléfono."""
        if not text or len(text) > MAX_CHARS or not self.available:
            return False
        self._last = text
        # wl-copy deja un proceso sirviendo el texto: sin tuberías heredadas.
        proc = await asyncio.create_subprocess_exec(
            "wl-copy", "--type", "text/plain",
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            assert proc.stdin is not None
            proc.stdin.write(text.encode("utf-8"))
            await proc.stdin.drain()
            proc.stdin.close()
            return await asyncio.wait_for(proc.wait(), timeout=3.0) == 0
        except (OSError, asyncio.TimeoutError) as exc:
            LOGGER.debug("wl-copy: %s", exc)
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            return False

    def watch(self, wanted: bool) -> None:
        if wanted and self._task is None and self.available:
            self._task = asyncio.create_task(self._watch(), name="aidylink-clipboard")
        elif not wanted and self._task is not None:
            self._task.cancel()
            self._task = None

    async def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def current(self) -> str:
        types = (await _read("--list-types")).decode("utf-8", "replace").splitlines()
        if not shareable(types):
            return ""
        text = (await _read("--no-newline", "--type", "text")).decode("utf-8", "replace")
        return text if len(text) <= MAX_CHARS else ""

    async def _watch(self) -> None:
        proc = await asyncio.create_subprocess_exec(
            "wl-paste", "--watch", "echo",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            assert proc.stdout is not None
            while await proc.stdout.readline():
                text = await self.current()
                if text and text != self._last:
                    self._last = text
                    await self._on_text(text)
        finally:
            if proc.returncode is None:
                proc.terminate()
                await proc.wait()

    async def send_current(self, deliver: Callable[[str], Awaitable[None]]) -> None:
        """Lo que ya había en el PC, para un teléfono recién conectado."""
        if not self.available:
            return
        text = await self.current()
        if text:
            self._last = text
            await deliver(text)
