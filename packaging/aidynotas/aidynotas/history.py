"""Deshacer y rehacer (Gtk.TextBuffer de GTK 3 no lo trae)."""

from __future__ import annotations

from dataclasses import dataclass

LIMIT = 1000


@dataclass
class Edit:
    insert: bool
    offset: int
    text: str


class History:
    def __init__(self) -> None:
        self._undo: list[list[Edit]] = []
        self._redo: list[list[Edit]] = []
        self._group: list[Edit] | None = None
        self._depth = 0

    def clear(self) -> None:
        self.__init__()

    def begin(self) -> None:
        self._depth += 1

    def end(self) -> None:
        self._depth = max(0, self._depth - 1)
        if self._depth == 0 and self._group:
            self._push(self._group)
            self._group = None

    def record(self, edit: Edit) -> None:
        self._redo.clear()
        if self._depth:
            if self._group is None:
                self._group = []
            self._group.append(edit)
        else:
            self._push([edit])

    def _push(self, group: list[Edit]) -> None:
        if self._undo and len(group) == 1 and len(self._undo[-1]) == 1:
            if _merge(self._undo[-1][0], group[0]):
                return
        self._undo.append(group)
        del self._undo[:-LIMIT]

    def undo(self) -> list[Edit]:
        """Ediciones que hay que aplicar, en orden, para deshacer."""
        if not self._undo:
            return []
        group = self._undo.pop()
        self._redo.append(group)
        return [Edit(not edit.insert, edit.offset, edit.text) for edit in reversed(group)]

    def redo(self) -> list[Edit]:
        if not self._redo:
            return []
        group = self._redo.pop()
        self._undo.append(group)
        return [Edit(edit.insert, edit.offset, edit.text) for edit in group]


def _merge(last: Edit, new: Edit) -> bool:
    """Junta lo que se teclea seguido, palabra por palabra."""
    if last.insert != new.insert or len(new.text) != 1 or "\n" in (new.text, last.text[-1:]):
        return False
    if new.insert:
        starts_word = last.text[-1:].isspace() and not new.text.isspace()
        if starts_word or new.offset != last.offset + len(last.text):
            return False
        last.text += new.text
        return True
    if new.offset + 1 == last.offset:  # Retroceso
        last.offset = new.offset
        last.text = new.text + last.text
        return True
    if new.offset == last.offset:  # Suprimir
        last.text += new.text
        return True
    return False
