"""Folder sizes computed in one background thread.

Walking a big folder can take seconds on a modest laptop with a slow disk, so
the window never does it itself: it asks FolderSizer, keeps working, and gets
a callback (from the worker thread) when each size is ready.

- focus(path): the folder the user is looking at; it jumps the queue and a
  previous focus that is still running is abandoned.
- queue_all(paths): «Calcular tamaño de las carpetas» for the whole listing.
- reset(): the user went to another folder; everything pending is dropped.
- forget(): files changed; cached sizes may be stale.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from pathlib import Path

from .fs import FolderSize, folder_size


class FolderSizer:
    def __init__(
        self,
        notify: Callable[[str, FolderSize], None],
        compute: Callable[..., FolderSize] = folder_size,
    ) -> None:
        self._notify = notify
        self._compute = compute
        self._cond = threading.Condition()
        self._queue: list[str] = []
        self._bulk: set[str] = set()
        self._focus: str | None = None
        self._running: str | None = None
        self._abort = False
        self._closed = False
        self._thread: threading.Thread | None = None
        self.cache: dict[str, FolderSize] = {}

    # --- Peticiones desde la ventana ---------------------------------------

    def get(self, path: Path | str) -> FolderSize | None:
        return self.cache.get(str(path))

    def is_pending(self, path: Path | str) -> bool:
        key = str(path)
        with self._cond:
            return key == self._running or key in self._queue

    def focus(self, path: Path | str | None) -> None:
        key = str(path) if path is not None else None
        with self._cond:
            old = self._focus
            self._focus = key
            if old is not None and old != key and old not in self._bulk:
                if old in self._queue:
                    self._queue.remove(old)
                if self._running == old:
                    self._abort = True
            if key is None or key in self.cache or key == self._running:
                return
            if key in self._queue:
                self._queue.remove(key)
            self._queue.insert(0, key)
            self._start()
            self._cond.notify_all()

    def queue_all(self, paths: Iterable[Path | str]) -> list[str]:
        """Queue every folder not yet measured; returns the ones queued."""
        added: list[str] = []
        with self._cond:
            for path in paths:
                key = str(path)
                if key in self.cache:
                    continue
                self._bulk.add(key)
                if key != self._running and key not in self._queue:
                    self._queue.append(key)
                    added.append(key)
            if added:
                self._start()
                self._cond.notify_all()
        return added

    def reset(self) -> None:
        with self._cond:
            self._queue.clear()
            self._bulk.clear()
            self._focus = None
            if self._running is not None:
                self._abort = True

    def forget(self) -> None:
        with self._cond:
            self.cache.clear()

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._abort = True
            self._queue.clear()
            self._cond.notify_all()

    # --- Hilo de trabajo -----------------------------------------------------

    def _start(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._work, name="aidycexplorer-sizes", daemon=True)
            self._thread.start()

    def _cancelled(self) -> bool:
        return self._abort or self._closed

    def _work(self) -> None:
        while True:
            with self._cond:
                while not self._queue and not self._closed:
                    self._cond.wait()
                if self._closed:
                    return
                key = self._queue.pop(0)
                self._running = key
                self._abort = False
            result = self._compute(Path(key), cancelled=self._cancelled)
            with self._cond:
                aborted = self._abort or self._closed
                self._running = None
                self._abort = False
                if not aborted:
                    self.cache[key] = result
                    self._bulk.discard(key)
            if not aborted:
                self._notify(key, result)
