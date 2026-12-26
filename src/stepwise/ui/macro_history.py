"""Snapshot-based Undo/Redo history stack for Macro editing."""

from __future__ import annotations

import copy
from typing import Any


class MacroUndoStack:
    """Bounded undo/redo stack storing serialized Macro dictionary snapshots."""

    def __init__(self, max_depth: int = 50) -> None:
        self._max_depth = max(1, int(max_depth))
        self._undo: list[dict[str, Any]] = []
        self._redo: list[dict[str, Any]] = []

    @property
    def can_undo(self) -> bool:
        return bool(self._undo)

    @property
    def can_redo(self) -> bool:
        return bool(self._redo)

    def clear(self) -> None:
        self._undo.clear()
        self._redo.clear()

    def push(self, snapshot: dict[str, Any]) -> None:
        """Record a pre-edit macro snapshot and clear redo history."""
        cloned = copy.deepcopy(snapshot)
        if self._undo and self._undo[-1] == cloned:
            return
        self._undo.append(cloned)
        if len(self._undo) > self._max_depth:
            self._undo.pop(0)
        self._redo.clear()

    def push_if_changed(
        self,
        before_snapshot: dict[str, Any],
        after_snapshot: dict[str, Any],
    ) -> bool:
        """Push before_snapshot only if after_snapshot actually differs. Preserves redo on no-op."""
        if before_snapshot == after_snapshot:
            return False
        self.push(before_snapshot)
        return True

    def undo(self, current_snapshot: dict[str, Any]) -> dict[str, Any] | None:
        """Pop the previous state and save current state onto the redo stack."""
        if not self._undo:
            return None
        self._redo.append(copy.deepcopy(current_snapshot))
        return copy.deepcopy(self._undo.pop())

    def redo(self, current_snapshot: dict[str, Any]) -> dict[str, Any] | None:
        """Pop the next state from redo and push current state onto the undo stack."""
        if not self._redo:
            return None
        self._undo.append(copy.deepcopy(current_snapshot))
        if len(self._undo) > self._max_depth:
            self._undo.pop(0)
        return copy.deepcopy(self._redo.pop())
