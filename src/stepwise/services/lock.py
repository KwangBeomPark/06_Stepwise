"""File-based collaborative editing lock for .swm archives (Section 13.2).

Prevents accidental concurrent overwrites on shared network drives.
"""

from __future__ import annotations

import getpass
import json
import os
import platform
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Literal

STALE_LOCK_TIMEOUT_SECONDS = 300  # 5 minutes
_MUTEX_STALE_SECONDS = 5.0
_INPROC_LOCKS_GUARD = threading.Lock()
_INPROC_LOCKS: dict[str, threading.Lock] = {}


def _get_inproc_lock(lock_path: str) -> threading.Lock:
    key = os.path.normcase(os.path.abspath(lock_path))
    with _INPROC_LOCKS_GUARD:
        lk = _INPROC_LOCKS.get(key)
        if lk is None:
            lk = threading.Lock()
            _INPROC_LOCKS[key] = lk
        return lk


def _filesystem_now(directory: str) -> float:
    """Return current mtime according to the filesystem hosting ``directory``.

    Using a same-filesystem probe avoids local-vs-SMB clock skew when checking
    whether a mutex file is stale.
    """
    try:
        fd, probe_path = tempfile.mkstemp(prefix=".lockprobe_", suffix=".tmp", dir=directory)
        try:
            os.close(fd)
            return os.path.getmtime(probe_path)
        finally:
            try:
                os.remove(probe_path)
            except OSError:
                pass
    except OSError:
        return time.time()


def _read_text_quiet(path: str) -> str | None:
    try:
        with open(path, encoding="ascii") as f:
            return f.read().strip()
    except OSError:
        return None


@contextmanager
def _cross_process_lock_guard(lock_path: str, timeout: float = 2.0) -> Iterator[None]:
    """Serialize read-check-mutate operations across threads and OS processes."""
    inproc = _get_inproc_lock(lock_path)
    mutex_path = f"{lock_path}.mutex"
    mutex_dir = os.path.dirname(os.path.abspath(mutex_path)) or "."
    my_payload = f"{os.getpid()}:{uuid.uuid4().hex}"
    with inproc:
        acquired = False
        deadline = time.monotonic() + timeout
        missing_perm_errors = 0
        while True:
            try:
                fd = os.open(mutex_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                try:
                    os.write(fd, my_payload.encode("ascii"))
                finally:
                    os.close(fd)
                acquired = True
                break
            except FileExistsError as err:
                missing_perm_errors = 0
                try:
                    stale_mtime = os.path.getmtime(mutex_path)
                    fs_now = _filesystem_now(mutex_dir)
                    if (fs_now - stale_mtime) > _MUTEX_STALE_SECONDS:
                        # Only open/read mutex when already past stale threshold so live
                        # mutexes are not held open on Windows during owner unlink.
                        stale_payload = _read_text_quiet(mutex_path)
                        if stale_payload is not None and _read_text_quiet(mutex_path) == stale_payload:
                            os.remove(mutex_path)
                            continue
                except OSError:
                    pass
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for lock mutex: {mutex_path}") from err
                time.sleep(0.01)
            except PermissionError as err:
                # Distinguish transient Windows DELETE_PENDING / contention from read-only dirs.
                if not os.path.exists(mutex_path):
                    missing_perm_errors += 1
                    if missing_perm_errors >= 5:
                        raise
                else:
                    missing_perm_errors = 0
                    try:
                        stale_mtime = os.path.getmtime(mutex_path)
                        fs_now = _filesystem_now(mutex_dir)
                        if (fs_now - stale_mtime) > _MUTEX_STALE_SECONDS:
                            stale_payload = _read_text_quiet(mutex_path)
                            if (
                                stale_payload is not None
                                and _read_text_quiet(mutex_path) == stale_payload
                            ):
                                os.remove(mutex_path)
                                continue
                    except OSError:
                        pass
                if time.monotonic() >= deadline:
                    raise TimeoutError(f"Timed out waiting for lock mutex: {mutex_path}") from err
                time.sleep(0.01)
        try:
            yield
        finally:
            if acquired:
                for attempt in range(10):
                    try:
                        with open(mutex_path, encoding="ascii") as mf:
                            cur_payload = mf.read().strip()
                        if cur_payload != my_payload:
                            break
                        os.remove(mutex_path)
                        break
                    except FileNotFoundError:
                        break
                    except PermissionError:
                        if attempt >= 9:
                            break
                        time.sleep(0.01)
                    except OSError:
                        break


def _atomic_write_json(path: str, payload: dict[str, object]) -> None:
    parent = os.path.dirname(os.path.abspath(path)) or "."
    fd, tmp_path = tempfile.mkstemp(prefix=".locktmp_", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        for attempt in range(15):
            try:
                os.replace(tmp_path, path)
                break
            except PermissionError:
                if attempt >= 14:
                    raise
                time.sleep(0.015)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


@dataclass
class LockInfo:
    user: str
    machine: str
    started_at: str
    heartbeat_at: str
    token: str = ""
    pid: int = 0

    def to_dict(self) -> dict[str, object]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> LockInfo:
        raw_pid = data.get("pid", 0)
        try:
            pid_int = int(raw_pid) if raw_pid is not None else 0
        except (TypeError, ValueError):
            pid_int = 0
        return cls(
            user=str(data.get("user", "Unknown")),
            machine=str(data.get("machine", "Unknown")),
            started_at=str(data.get("started_at", "")),
            heartbeat_at=str(data.get("heartbeat_at", "")),
            token=str(data.get("token", "")),
            pid=pid_int,
        )


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _parse_iso_utc(raw: str) -> datetime | None:
    if not raw:
        return None
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        # Backward compatibility for legacy naive local timestamps
        local_tz = datetime.now().astimezone().tzinfo
        dt = dt.replace(tzinfo=local_tz)
    return dt.astimezone(UTC)


def get_lock_file_path(swm_path: str) -> str:
    return f"{swm_path}.lock"


def check_lock_status(swm_path: str) -> tuple[bool, LockInfo | None, bool]:
    """Check if macro is locked.

    Returns: (is_locked, lock_info, is_stale)
    """
    lock_path = get_lock_file_path(swm_path)
    if not os.path.exists(lock_path):
        return False, None, False

    try:
        with open(lock_path, encoding="utf-8") as f:
            data = json.load(f)
        info = LockInfo.from_dict(data)

        # Parse heartbeat in UTC so mixed-timezone machines agree on staleness
        is_stale = False
        if info.heartbeat_at:
            try:
                hb_utc = _parse_iso_utc(info.heartbeat_at)
                if hb_utc is None:
                    is_stale = True
                else:
                    age_sec = (_utc_now() - hb_utc).total_seconds()
                    if age_sec > STALE_LOCK_TIMEOUT_SECONDS:
                        is_stale = True
            except Exception:
                is_stale = True

        return True, info, is_stale
    except Exception:
        # Broken lock file
        return True, None, True


def is_lock_owned_by(
    info: LockInfo | None,
    *,
    expected_token: str | None = None,
    user: str | None = None,
    machine: str | None = None,
) -> bool:
    """Return True only if info matches our unique lock session token (or legacy identity)."""
    if info is None:
        return False
    if expected_token and info.token:
        return info.token == expected_token
    if expected_token and not info.token:
        # Legacy lock without token cannot prove same-process session ownership when token is provided
        return False
    cur_user = user if user is not None else getpass.getuser()
    cur_machine = machine if machine is not None else platform.node()
    return info.user == cur_user and info.machine == cur_machine and (info.pid in (0, os.getpid()))


class LockConflictError(PermissionError):
    """Raised when a macro lock is actively held by another editing session."""

    def __init__(self, message: str, info: LockInfo | None = None) -> None:
        super().__init__(message)
        self.info = info


def acquire_lock(
    swm_path: str,
    force: bool = False,
    token: str | None = None,
) -> LockInfo:
    """Acquire edit lock for a macro file atomically under cross-process mutex.

    Raises LockConflictError (subclass of PermissionError) if already locked by
    another active session and ``force`` is False.
    """
    lock_path = get_lock_file_path(swm_path)
    current_user = getpass.getuser()
    current_machine = platform.node()

    with _cross_process_lock_guard(lock_path):
        is_locked, info, is_stale = check_lock_status(swm_path)
        if is_locked and not force and not is_stale:
            if not is_lock_owned_by(
                info,
                expected_token=token,
                user=current_user,
                machine=current_machine,
            ):
                who = info.user if info else "Unknown"
                where = info.machine if info else "Unknown"
                raise LockConflictError(
                    f"Macro is currently being edited by '{who}' on '{where}'.",
                    info=info,
                )

        now_str = _utc_now().isoformat()
        lock_info = LockInfo(
            user=current_user,
            machine=current_machine,
            started_at=now_str,
            heartbeat_at=now_str,
            token=token or str(uuid.uuid4()),
            pid=os.getpid(),
        )
        _atomic_write_json(lock_path, lock_info.to_dict())
        return lock_info


def restore_lock(
    swm_path: str,
    prior_info: LockInfo,
    expected_current_token: str | None = None,
) -> bool:
    """Restore a colleague's LockInfo if our session still holds the taken-over lock."""
    lock_path = get_lock_file_path(swm_path)
    try:
        with _cross_process_lock_guard(lock_path):
            if expected_current_token is not None and os.path.exists(lock_path):
                try:
                    with open(lock_path, encoding="utf-8") as f:
                        data = json.load(f)
                    if str(data.get("token") or "") != expected_current_token:
                        return False
                except Exception:
                    return False
            _atomic_write_json(lock_path, prior_info.to_dict())
            return True
    except (OSError, TimeoutError):
        return False


HeartbeatStatus = Literal["ok", "lost", "transient_error"]


def heartbeat_lock_status(
    swm_path: str, expected_token: str | None = None
) -> HeartbeatStatus:
    """Update heartbeat timestamp atomically and distinguish loss vs transient I/O errors."""
    lock_path = get_lock_file_path(swm_path)
    try:
        with _cross_process_lock_guard(lock_path):
            if not os.path.exists(lock_path):
                return "lost"
            with open(lock_path, encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return "lost"
            if expected_token is not None:
                file_token = str(data.get("token") or "")
                if file_token != expected_token:
                    return "lost"
            data["heartbeat_at"] = _utc_now().isoformat()
            _atomic_write_json(lock_path, data)
            return "ok"
    except (OSError, TimeoutError, json.JSONDecodeError):
        return "transient_error"


def heartbeat_lock(swm_path: str, expected_token: str | None = None) -> bool:
    """Update heartbeat timestamp atomically only if the lock still belongs to this session."""
    return heartbeat_lock_status(swm_path, expected_token=expected_token) == "ok"


def release_lock(swm_path: str, expected_token: str | None = None) -> bool:
    """Release and delete the edit lock file atomically only if owned by expected_token."""
    lock_path = get_lock_file_path(swm_path)
    try:
        with _cross_process_lock_guard(lock_path):
            if not os.path.exists(lock_path):
                return False
            if expected_token is not None:
                try:
                    with open(lock_path, encoding="utf-8") as f:
                        data = json.load(f)
                    if str(data.get("token") or "") != expected_token:
                        return False
                except Exception:
                    return False
            os.remove(lock_path)
            return True
    except OSError:
        return False
    except TimeoutError:
        return False
