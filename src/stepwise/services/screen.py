"""Screen capture, DPI inquiry, and session availability detection.

Uses mss for high-performance grab and detects black screens/session lockouts.
"""

from __future__ import annotations

import ctypes
from collections.abc import Sequence
from ctypes import wintypes

import mss
import numpy as np

from stepwise.engine.errors import ScreenUnavailableError

user32 = ctypes.windll.user32
shcore = getattr(ctypes.windll, "shcore", None)


def get_screen_info() -> dict[str, int]:
    """Retrieve primary monitor resolution, scale percentage, and monitor count."""
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass

    w = user32.GetSystemMetrics(0)  # SM_CXSCREEN
    h = user32.GetSystemMetrics(1)  # SM_CYSCREEN
    mon_count = user32.GetSystemMetrics(80)  # SM_CMONITORS

    scale_percent = 100
    try:
        if hasattr(user32, "GetDpiForSystem"):
            dpi = user32.GetDpiForSystem()
            scale_percent = int(round((dpi / 96.0) * 100))
        elif shcore and hasattr(shcore, "GetDpiForMonitor"):
            point = wintypes.POINT(0, 0)
            h_mon = user32.MonitorFromPoint(point, 1)  # MONITOR_DEFAULTTOPRIMARY
            dpi_x = wintypes.UINT()
            dpi_y = wintypes.UINT()
            if shcore.GetDpiForMonitor(h_mon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
                scale_percent = int(round((dpi_x.value / 96.0) * 100))
    except Exception:
        pass

    return {
        "width": w if w > 0 else 1920,
        "height": h if h > 0 else 1080,
        "scale_percent": scale_percent,
        "monitor_count": mon_count if mon_count > 0 else 1,
    }


def get_virtual_screen_bounds() -> tuple[int, int, int, int]:
    """Return full virtual desktop bounds (left, top, width, height) in physical pixels."""
    try:
        user32.SetProcessDPIAware()
    except Exception:
        pass
    left = user32.GetSystemMetrics(76)  # SM_XVIRTUALSCREEN
    top = user32.GetSystemMetrics(77)  # SM_YVIRTUALSCREEN
    w = user32.GetSystemMetrics(78)  # SM_CXVIRTUALSCREEN
    h = user32.GetSystemMetrics(79)  # SM_CYVIRTUALSCREEN
    if w > 0 and h > 0:
        return (left, top, w, h)
    info = get_screen_info()
    return (0, 0, info["width"], info["height"])


def _monitor_scale_for_point(x: int, y: int, fallback_scale: int) -> int:
    try:
        if shcore and hasattr(shcore, "GetDpiForMonitor"):
            point = wintypes.POINT(int(x), int(y))
            h_mon = user32.MonitorFromPoint(point, 2)  # MONITOR_DEFAULTTONEAREST
            dpi_x = wintypes.UINT()
            dpi_y = wintypes.UINT()
            if shcore.GetDpiForMonitor(h_mon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
                if dpi_x.value > 0:
                    return int(round((dpi_x.value / 96.0) * 100))
    except Exception:
        pass
    return fallback_scale


def list_monitors() -> list[dict[str, int]]:
    """Return metadata for each physical monitor in mss order (1-based index)."""
    fallback_scale = get_screen_info()["scale_percent"]
    try:
        mss_cls = getattr(mss, "MSS", mss.mss)
        with mss_cls() as sct:
            monitors = sct.monitors
            items: list[dict[str, int]] = []
            for idx, m in enumerate(monitors[1:], start=1):
                left = int(m["left"])
                top = int(m["top"])
                width = int(m["width"])
                height = int(m["height"])
                scale = _monitor_scale_for_point(left + width // 2, top + height // 2, fallback_scale)
                items.append(
                    {
                        "index": idx,
                        "left": left,
                        "top": top,
                        "width": width,
                        "height": height,
                        "scale_percent": scale,
                    }
                )
            if items:
                return items
    except Exception:
        pass
    info = get_screen_info()
    return [
        {
            "index": 1,
            "left": 0,
            "top": 0,
            "width": info["width"],
            "height": info["height"],
            "scale_percent": fallback_scale,
        }
    ]


def _select_primary_monitor(monitors: Sequence[dict[str, int]]) -> dict[str, int]:
    """Select the Windows primary monitor from mss.monitors regardless of enumeration order."""
    physical = monitors[1:] if len(monitors) > 1 else monitors
    for m in physical:
        if m.get("is_primary") is True:
            return m
    for m in physical:
        if int(m.get("left", 1)) == 0 and int(m.get("top", 1)) == 0:
            return m
    return monitors[1] if len(monitors) > 1 else monitors[0]


def _is_pitch_black(arr: np.ndarray) -> bool:
    """Check whether RGB pixels (excluding alpha) are uniformly pitch black."""
    if arr.size == 0:
        return False
    rgb = arr[..., :3] if arr.ndim == 3 and arr.shape[2] >= 3 else arr
    return float(np.mean(rgb)) < 1.0 and float(np.std(rgb)) < 0.5


def _check_frame_not_black(
    frame: np.ndarray,
    bbox: dict[str, int],
    primary: dict[str, int] | None = None,
) -> None:
    """Raise ScreenUnavailableError if captured buffer (or primary slice in full grab) is pitch black."""
    if _is_pitch_black(frame):
        raise ScreenUnavailableError(
            "Screen is pitch black (session may be locked, minimized, or disconnected)."
        )
    if primary is not None:
        rel_x = int(primary["left"]) - int(bbox["left"])
        rel_y = int(primary["top"]) - int(bbox["top"])
        px1 = max(0, rel_x)
        py1 = max(0, rel_y)
        px2 = min(frame.shape[1], rel_x + int(primary["width"]))
        py2 = min(frame.shape[0], rel_y + int(primary["height"]))
        if px2 > px1 and py2 > py1:
            if _is_pitch_black(frame[py1:py2, px1:px2]):
                raise ScreenUnavailableError(
                    "Primary monitor is pitch black (session may be locked, minimized, or disconnected)."
                )


def capture_screen(
    region: Sequence[int] | None = None,
    check_black_screen: bool = True,
    monitor_index: int | None = None,
) -> np.ndarray:
    """Capture screen or region as numpy array (BGRA).

    - region: [x, y, w, h] in physical virtual-desktop pixels. If None, primary
      monitor (or monitor_index when supplied) is captured.
    - monitor_index: 1-based mss physical monitor index matching ``list_monitors()[k]["index"]``
      (``0`` captures the full virtual desktop).
    - Raises ScreenUnavailableError if capture fails or screen is pitch black.
    """
    try:
        mss_cls = getattr(mss, "MSS", mss.mss)
        with mss_cls() as sct:
            monitors = sct.monitors
            primary = _select_primary_monitor(monitors)
            check_primary_slice = False

            if region is not None:
                rx, ry, rw, rh = region
                bbox = {
                    "left": int(rx),
                    "top": int(ry),
                    "width": max(1, int(rw)),
                    "height": max(1, int(rh)),
                }
            elif monitor_index is not None and 0 <= monitor_index < len(monitors):
                bbox = monitors[monitor_index]
                check_primary_slice = monitor_index == 0 and len(monitors) > 1
            else:
                bbox = primary

            raw = sct.grab(bbox)
            frame = np.array(raw, dtype=np.uint8)

            if check_black_screen:
                if region is not None:
                    # A small region may legitimately sit over a dark background; confirm
                    # against the primary monitor before reporting a locked/black session.
                    if _is_pitch_black(frame):
                        primary_frame = np.array(sct.grab(primary), dtype=np.uint8)
                        if _is_pitch_black(primary_frame):
                            raise ScreenUnavailableError(
                                "Screen is pitch black (session may be locked, minimized, or disconnected)."
                            )
                else:
                    _check_frame_not_black(frame, bbox, primary if check_primary_slice else None)

            return frame
    except ScreenUnavailableError:
        raise
    except Exception as e:
        raise ScreenUnavailableError(
            f"Screen capture failed (session may be disconnected or desktop is non-interactive): {e}"
        ) from e


def capture_virtual_screen(check_black_screen: bool = True) -> tuple[np.ndarray, int, int]:
    """Capture the full virtual desktop across all monitors and return (frame, origin_x, origin_y)."""
    try:
        mss_cls = getattr(mss, "MSS", mss.mss)
        with mss_cls() as sct:
            monitors = sct.monitors
            bbox = monitors[0]
            primary = _select_primary_monitor(monitors) if len(monitors) > 1 else None
            raw = sct.grab(bbox)
            frame = np.array(raw, dtype=np.uint8)

            if check_black_screen:
                _check_frame_not_black(frame, bbox, primary)

            return frame, int(bbox["left"]), int(bbox["top"])
    except ScreenUnavailableError:
        raise
    except Exception as e:
        raise ScreenUnavailableError(
            f"Screen capture failed (session may be disconnected or desktop is non-interactive): {e}"
        ) from e
