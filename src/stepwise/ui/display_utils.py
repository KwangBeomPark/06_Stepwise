"""Multi-monitor physical-to-Qt-logical coordinate helpers for UI overlays."""

from __future__ import annotations

from PySide6.QtCore import QPoint
from PySide6.QtGui import QGuiApplication, QScreen
from PySide6.QtWidgets import QApplication

from stepwise.services.screen import list_monitors

_REAL_LIST_MONITORS = list_monitors
_MONITOR_CACHE_KEY: tuple[object, ...] | None = None
_MONITOR_CACHE_VALUE: list[dict[str, int]] | None = None
_SIGNALS_HOOKED = False


def clear_display_cache() -> None:
    global _MONITOR_CACHE_KEY, _MONITOR_CACHE_VALUE
    _MONITOR_CACHE_KEY = None
    _MONITOR_CACHE_VALUE = None


def _ensure_cache_hooks() -> None:
    global _SIGNALS_HOOKED
    if _SIGNALS_HOOKED:
        return
    app = QGuiApplication.instance()
    if app is not None:
        _SIGNALS_HOOKED = True
        try:
            app.screenAdded.connect(lambda _s: clear_display_cache())
            app.screenRemoved.connect(lambda _s: clear_display_cache())
            app.primaryScreenChanged.connect(lambda _s: clear_display_cache())
        except Exception:
            pass


def _get_cached_monitors(screens: list[QScreen]) -> list[dict[str, int]]:
    global _MONITOR_CACHE_KEY, _MONITOR_CACHE_VALUE
    if list_monitors is not _REAL_LIST_MONITORS:
        return list_monitors()
    _ensure_cache_hooks()
    scr_sig = tuple(
        (s.geometry().getRect(), float(s.devicePixelRatio())) for s in screens
    )
    key = (id(QApplication.screens), scr_sig)
    if _MONITOR_CACHE_KEY == key and _MONITOR_CACHE_VALUE is not None:
        return _MONITOR_CACHE_VALUE
    monitors = list_monitors()
    _MONITOR_CACHE_KEY = key
    _MONITOR_CACHE_VALUE = monitors
    return monitors


def _sign(val: int) -> int:
    return -1 if val < 0 else (1 if val > 0 else 0)


def _size_matches(mon: dict[str, int], exp_w: int, exp_h: int) -> bool:
    return abs(mon["width"] - exp_w) <= 8 and abs(mon["height"] - exp_h) <= 8


def match_qscreen_to_physical_monitor(
    qscreen: QScreen | None,
    *,
    monitors: list[dict[str, int]] | None = None,
) -> dict[str, int] | None:
    """Find the physical monitor dictionary corresponding to a Qt QScreen."""
    if qscreen is None:
        return None
    screens = QApplication.screens()
    mons = monitors if monitors is not None else _get_cached_monitors(screens)
    if not mons:
        return None
    if len(screens) <= 1:
        return mons[0]

    q_geom = qscreen.geometry()
    q_dpr = float(qscreen.devicePixelRatio()) or 1.0
    exp_w = int(round(q_geom.width() * q_dpr))
    exp_h = int(round(q_geom.height() * q_dpr))

    # 1. Qt 6 preserves each monitor's physical top-left origin while scaling width/height
    exact_origin = [
        mon for mon in mons if mon["left"] == q_geom.x() and mon["top"] == q_geom.y()
    ]
    if exact_origin:
        for mon in exact_origin:
            if _size_matches(mon, exp_w, exp_h):
                return mon
        return exact_origin[0]

    if q_geom.x() == 0 and q_geom.y() == 0:
        for mon in mons:
            if mon["left"] == 0 and mon["top"] == 0:
                return mon
        return mons[0]

    non_origin = [m for m in mons if m["left"] != 0 or m["top"] != 0]

    # 2. Exact sign quadrant + size match among non-origin monitors, closest unscaled origin
    exact_sign_matches = [
        mon
        for mon in non_origin
        if _sign(q_geom.x()) == _sign(mon["left"])
        and _sign(q_geom.y()) == _sign(mon["top"])
        and _size_matches(mon, exp_w, exp_h)
    ]
    if exact_sign_matches:
        return min(
            exact_sign_matches,
            key=lambda m: (m["left"] - q_geom.x()) ** 2 + (m["top"] - q_geom.y()) ** 2,
        )

    # Fallback quadrant (< 0) + size match among non-origin monitors
    neg_quad_matches = [
        mon
        for mon in non_origin
        if (q_geom.x() < 0) == (mon["left"] < 0)
        and (q_geom.y() < 0) == (mon["top"] < 0)
        and _size_matches(mon, exp_w, exp_h)
    ]
    if neg_quad_matches:
        return min(
            neg_quad_matches,
            key=lambda m: (m["left"] - q_geom.x()) ** 2 + (m["top"] - q_geom.y()) ** 2,
        )

    # 3. Positional index match among non-origin monitors when size matches
    idx: int | None = None
    try:
        idx = screens.index(qscreen)
    except ValueError:
        idx = None

    if idx is not None and 0 <= idx < len(mons):
        mon = mons[idx]
        if mon in non_origin and _size_matches(mon, exp_w, exp_h):
            return mon

    # 4. Any non-origin monitor matching expected physical size
    for mon in non_origin:
        if _size_matches(mon, exp_w, exp_h):
            return mon

    if non_origin and len(non_origin) == 1:
        return non_origin[0]
    if idx is not None and 0 <= idx < len(mons):
        return mons[idx]
    return mons[0]


def find_monitor_and_qscreen_for_physical_point(
    phys_x: int, phys_y: int
) -> tuple[dict[str, int] | None, QScreen | None]:
    """Locate the physical monitor and corresponding QScreen containing physical (phys_x, phys_y)."""
    screens = QApplication.screens()
    monitors = _get_cached_monitors(screens)
    if not monitors or not screens:
        return None, QApplication.primaryScreen()

    chosen_idx = 0
    best_dist = float("inf")
    for idx, mon in enumerate(monitors):
        left, top, width, height = mon["left"], mon["top"], mon["width"], mon["height"]
        if left <= phys_x < left + width and top <= phys_y < top + height:
            chosen_idx = idx
            break
        cx = left + width / 2.0
        cy = top + height / 2.0
        dist = (phys_x - cx) ** 2 + (phys_y - cy) ** 2
        if dist < best_dist:
            best_dist = dist
            chosen_idx = idx

    mon = monitors[chosen_idx]
    target_key = (mon["left"], mon["top"], mon["width"], mon["height"])
    matched_qscreen: QScreen | None = None
    for scr in screens:
        scr_mon = match_qscreen_to_physical_monitor(scr, monitors=monitors)
        if scr_mon is None:
            continue
        if (
            scr_mon["left"],
            scr_mon["top"],
            scr_mon["width"],
            scr_mon["height"],
        ) == target_key or scr_mon.get("index") == mon.get("index"):
            matched_qscreen = scr
            break
    if matched_qscreen is None:
        # Geometric fallback using monitor center vs QScreen bounds before primaryScreen
        mcx = mon["left"] + mon["width"] // 2
        mcy = mon["top"] + mon["height"] // 2
        for scr in screens:
            if scr.geometry().contains(QPoint(mcx, mcy)):
                matched_qscreen = scr
                break
        if matched_qscreen is None:
            matched_qscreen = QApplication.primaryScreen() or screens[0]
    return mon, matched_qscreen


def map_physical_point_to_qt(
    phys_x: int,
    phys_y: int,
    *,
    primary_screen: QScreen | None = None,
) -> tuple[QScreen | None, int, int, float]:
    """Map physical desktop (phys_x, phys_y) to Qt logical (log_x, log_y, dpr)."""
    primary = primary_screen if primary_screen is not None else QApplication.primaryScreen()
    screens = QApplication.screens()

    # Preserve fake/mocked primaryScreen behavior and single-monitor formula
    if primary is not None and (primary not in screens or len(screens) <= 1):
        dpr = float(primary.devicePixelRatio()) or 1.0
        origin = primary.geometry().topLeft()
        return (
            primary,
            int(round(phys_x / dpr)) + origin.x(),
            int(round(phys_y / dpr)) + origin.y(),
            dpr,
        )

    mon, qscreen = find_monitor_and_qscreen_for_physical_point(phys_x, phys_y)
    target = qscreen or primary
    if target is None:
        return None, int(phys_x), int(phys_y), 1.0
    dpr = float(target.devicePixelRatio()) or 1.0
    origin = target.geometry().topLeft() if target else QPoint(0, 0)
    mon_left = mon["left"] if mon else 0
    mon_top = mon["top"] if mon else 0
    log_x = origin.x() + int(round((phys_x - mon_left) / dpr))
    log_y = origin.y() + int(round((phys_y - mon_top) / dpr))
    return target, log_x, log_y, dpr
