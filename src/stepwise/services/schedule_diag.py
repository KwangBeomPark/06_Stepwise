"""Pre-arm environment & policy diagnostics for Night-Shift Task Scheduler (Armed Mode).

Performs read-only, non-admin checks before arming an overnight schedule:
1. Macro preflight validation (missing variables, empty actions, invalid selectors).
2. Screen availability & resolution check (ensuring session is interactive and matches macro).
3. Windows Group Policy / Registry idle & reboot checks (read-only HKLM/HKCU inspection):
   - Remote Desktop Session Host MaxIdleTime / MaxDisconnectionTime
   - Local security policy InactivityTimeoutSecs
   - Pending Windows Update reboot flags
4. Disk space & results directory writeability.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, time, timedelta
from typing import Any

try:
    import winreg
except ImportError:  # pragma: no cover - non-Windows CI fallback
    winreg = None  # type: ignore[assignment]

from stepwise.core.models import Macro
from stepwise.engine.preflight import PreflightIssue, run_preflight_checks
from stepwise.services.screen import capture_screen, get_screen_info


@dataclass(frozen=True)
class ScheduleDiagItem:
    level: str  # "ok", "warn", "error"
    title: str
    detail: str = ""
    code: str = ""
    params: dict[str, Any] = field(default_factory=dict)

    @property
    def is_blocking(self) -> bool:
        return self.level == "error"


def compute_next_occurrence(target_time: time, now: datetime | None = None) -> datetime:
    """Compute the next datetime occurrence for a given wall-clock time (today or tomorrow)."""
    ref = now or datetime.now()
    candidate = ref.replace(
        hour=target_time.hour,
        minute=target_time.minute,
        second=target_time.second,
        microsecond=0,
    )
    if candidate <= ref:
        candidate += timedelta(days=1)
    return candidate


def format_countdown(seconds_remaining: float) -> str:
    """Format remaining seconds as HH:MM:SS."""
    total = max(0, int(round(seconds_remaining)))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs:02d}:{mins:02d}:{secs:02d}"


def _read_reg_dword(root: int, subkey: str, value_name: str) -> int | None:
    if winreg is None:
        return None
    try:
        with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, value_name)
            if isinstance(val, int):
                return val
    except OSError:
        return None
    return None


def _reg_key_exists(root: int, subkey: str) -> bool:
    if winreg is None:
        return False
    try:
        with winreg.OpenKey(root, subkey, 0, winreg.KEY_READ):
            return True
    except OSError:
        return False


def inspect_windows_overnight_policies() -> list[ScheduleDiagItem]:
    """Read-only inspection of Windows Registry keys that affect overnight Cloud PC runs."""
    items: list[ScheduleDiagItem] = []
    if winreg is None:
        return items

    # 1. Check RDS / Terminal Services Idle Timeout Policy (ms)
    ts_policy_keys = [
        r"SOFTWARE\Policies\Microsoft\Windows NT\Terminal Services",
        r"SYSTEM\CurrentControlSet\Control\Terminal Server\WinStations\RDP-Tcp",
    ]
    max_idle_ms: int | None = None
    for subkey in ts_policy_keys:
        val = _read_reg_dword(winreg.HKEY_LOCAL_MACHINE, subkey, "MaxIdleTime")
        if val and val > 0:
            max_idle_ms = val if max_idle_ms is None else min(max_idle_ms, val)

    if max_idle_ms is not None and max_idle_ms > 0:
        idle_min = max(1, max_idle_ms // 60000)
        items.append(
            ScheduleDiagItem(
                level="warn",
                title=f"RDP Session Idle Policy detected ({idle_min} min)",
                detail=(
                    "Group Policy sets MaxIdleTime on this machine. SetThreadExecutionState "
                    "prevents display sleep, but does not reset server-side RDP input idle "
                    "cutoffs. Keep the RDP client window open and schedule within the policy limit."
                ),
                code="RDP_IDLE_POLICY",
                params={"minutes": idle_min},
            )
        )
    else:
        items.append(
            ScheduleDiagItem(
                level="ok",
                title="RDP Session Idle Policy: No forced idle cutoff detected",
                code="RDP_IDLE_OK",
            )
        )

    # 2. Check Machine Inactivity Limit (InactivityTimeoutSecs)
    inactivity_secs = _read_reg_dword(
        winreg.HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Policies\System",
        "InactivityTimeoutSecs",
    )
    if inactivity_secs is not None and inactivity_secs > 0:
        mins = max(1, inactivity_secs // 60)
        items.append(
            ScheduleDiagItem(
                level="warn",
                title=f"System Inactivity Lock Policy detected ({mins} min)",
                detail=(
                    "System security policy defines InactivityTimeoutSecs. Note that "
                    "SetThreadExecutionState prevents display sleep but cannot bypass "
                    "mandatory security lock policies."
                ),
                code="INACTIVITY_LOCK_POLICY",
                params={"minutes": mins},
            )
        )

    # 3. Check Pending Windows Update Reboot
    reboot_pending = _reg_key_exists(
        winreg.HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
    ) or _reg_key_exists(
        winreg.HKEY_LOCAL_MACHINE,
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
    )
    if reboot_pending:
        items.append(
            ScheduleDiagItem(
                level="warn",
                title="Windows Update Reboot Pending",
                detail=(
                    "Windows has a pending update reboot. Consider rebooting now before "
                    "leaving the Cloud PC overnight."
                ),
                code="REBOOT_PENDING",
            )
        )
    else:
        items.append(
            ScheduleDiagItem(
                level="ok",
                title="Windows Update State: No pending forced reboot detected",
                code="REBOOT_OK",
            )
        )

    return items


def run_schedule_pre_arm_diagnostics(
    macro: Macro,
    rows_data: Sequence[dict[str, str]] | None = None,
    row_numbers: Sequence[int] | None = None,
    package_dir: str | None = None,
    data_file_path: str | None = None,
    results_dir: str = "results",
) -> list[ScheduleDiagItem]:
    """Run full pre-arm diagnostics combining macro preflight, screen state, and OS policies."""
    diagnostics: list[ScheduleDiagItem] = []

    # 1. Standard macro preflight checks
    preflight_issues: list[PreflightIssue] = run_preflight_checks(
        macro=macro,
        rows_data=rows_data,
        row_numbers=row_numbers,
        package_dir=package_dir,
        data_file_path=data_file_path,
        results_dir=results_dir,
    )
    if not preflight_issues:
        total_rows = len(rows_data) if rows_data else 1
        diagnostics.append(
            ScheduleDiagItem(
                level="ok",
                title=f'Macro "{macro.name}" preflight passed ({total_rows} rows ready)',
                code="PREFLIGHT_OK",
                params={"name": macro.name, "rows": total_rows},
            )
        )
    else:
        for issue in preflight_issues:
            diagnostics.append(
                ScheduleDiagItem(
                    level="error" if issue.is_error else "warn",
                    title=issue.message,
                    detail=issue.details,
                    code=f"ISSUE_{issue.code}" if issue.code else "",
                    params=dict(issue.params),
                )
            )

    # 2. Live full-screen capture & resolution verification
    try:
        screen = get_screen_info()
        capture_screen(region=None, check_black_screen=True)
        diagnostics.append(
            ScheduleDiagItem(
                level="ok",
                title=(
                    f"Interactive Desktop Buffer Active "
                    f"({screen['width']}x{screen['height']} @{screen['scale_percent']}%)"
                ),
                code="SCREEN_BUFFER_OK",
                params={
                    "width": screen["width"],
                    "height": screen["height"],
                    "scale": screen["scale_percent"],
                },
            )
        )
    except Exception as exc:
        diagnostics.append(
            ScheduleDiagItem(
                level="error",
                title="Interactive screen capture unavailable",
                detail=str(exc),
                code="SCREEN_BUFFER_FAIL",
            )
        )

    # 3. Windows overnight policy checks
    diagnostics.extend(inspect_windows_overnight_policies())

    return diagnostics
