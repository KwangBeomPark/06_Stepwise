"""Lightweight background task runner delivering results safely to the Qt UI thread."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any

from PySide6.QtCore import QObject, Qt, Signal


class _TaskEmitter(QObject):
    """Per-task unparented QObject emitter so worker threads never touch parent lifetime."""

    completed = Signal(int, object)  # (task_id, result)
    failed = Signal(int, object)  # (task_id, exception)


class AsyncTaskRunner(QObject):
    """Run blocking I/O functions in a daemon thread and emit Qt signals on completion."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._next_id = 0
        self._lock = threading.Lock()
        self._destroyed = False
        self._active_ids: set[int] = set()
        self._emitters: dict[int, _TaskEmitter] = {}
        self._callbacks: dict[
            int,
            tuple[
                Callable[[Any], None] | None,
                Callable[[Exception], None] | None,
                Callable[[], None] | None,
            ],
        ] = {}
        self.destroyed.connect(self._on_destroyed)

    @property
    def is_busy(self) -> bool:
        with self._lock:
            return bool(self._active_ids)

    def _on_destroyed(self, _obj: object = None) -> None:
        with self._lock:
            self._destroyed = True
            self._active_ids.clear()
        self._callbacks.clear()
        self._emitters.clear()

    def cancel_all(self) -> None:
        """Invalidate pending callbacks so closed widgets ignore late completions."""
        with self._lock:
            self._active_ids.clear()
        self._callbacks.clear()
        self._emitters.clear()

    def run(
        self,
        fn: Callable[[], Any],
        *,
        on_success: Callable[[Any], None] | None = None,
        on_error: Callable[[Exception], None] | None = None,
        on_finally: Callable[[], None] | None = None,
        name: str = "StepwiseAsyncTask",
    ) -> int:
        emitter = _TaskEmitter()
        emitter.completed.connect(self._on_completed, Qt.ConnectionType.QueuedConnection)
        emitter.failed.connect(self._on_failed, Qt.ConnectionType.QueuedConnection)
        with self._lock:
            self._next_id += 1
            task_id = self._next_id
            self._active_ids.add(task_id)
            self._emitters[task_id] = emitter
            self._callbacks[task_id] = (on_success, on_error, on_finally)

        def _worker() -> None:
            try:
                res = fn()
                with self._lock:
                    alive = not self._destroyed and task_id in self._active_ids
                if alive:
                    emitter.completed.emit(task_id, res)
            except Exception as exc:
                with self._lock:
                    alive = not self._destroyed and task_id in self._active_ids
                if alive:
                    emitter.failed.emit(task_id, exc)
            finally:
                try:
                    emitter.deleteLater()
                except RuntimeError:
                    pass

        threading.Thread(target=_worker, daemon=True, name=name).start()
        return task_id

    def _on_completed(self, task_id: int, result: Any) -> None:
        self._emitters.pop(task_id, None)
        cbs = self._callbacks.pop(task_id, None)
        with self._lock:
            is_active = not self._destroyed and task_id in self._active_ids
            self._active_ids.discard(task_id)
        if not is_active or cbs is None:
            return
        on_success, _, on_finally = cbs
        try:
            if on_success is not None:
                on_success(result)
        finally:
            if on_finally is not None:
                on_finally()

    def _on_failed(self, task_id: int, exc: Any) -> None:
        self._emitters.pop(task_id, None)
        cbs = self._callbacks.pop(task_id, None)
        with self._lock:
            is_active = not self._destroyed and task_id in self._active_ids
            self._active_ids.discard(task_id)
        if not is_active or cbs is None:
            return
        _, on_error, on_finally = cbs
        try:
            if on_error is not None:
                on_error(exc)
        finally:
            if on_finally is not None:
                on_finally()
