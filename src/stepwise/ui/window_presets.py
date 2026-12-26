"""Shared standard window-size presets for Window Alignment UI components."""

from __future__ import annotations

from stepwise.ui.strings import Strings

WINDOW_PRESET_SPECS: tuple[tuple[str, int | None, int | None], ...] = (
    ("WINDOW_PRESET_1280_720", 1280, 720),
    ("WINDOW_PRESET_1600_900", 1600, 900),
    ("WINDOW_PRESET_1920_1040", 1920, 1040),
    ("WINDOW_PRESET_1024_768", 1024, 768),
    ("WINDOW_PRESET_CUSTOM", None, None),
)


def get_window_presets() -> list[tuple[str, int | None, int | None]]:
    """Return localized list of (label, width, height) tuples."""
    return [(getattr(Strings, key), w, h) for key, w, h in WINDOW_PRESET_SPECS]


def match_window_preset_index(width: int, height: int) -> int:
    """Return matching preset index, or index of Custom when no standard size matches."""
    for idx, (_, pw, ph) in enumerate(WINDOW_PRESET_SPECS):
        if pw is not None and ph is not None and width == pw and height == ph:
            return idx
    return len(WINDOW_PRESET_SPECS) - 1
