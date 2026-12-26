"""Pure execution & notification helper functions extracted from MainWindow."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from stepwise.core.models import Macro


def sanitize_webhook_error_details(
    row_details: Mapping[int, Mapping[str, str]],
) -> dict[int, str]:
    """Sanitize per-row error strings so sensitive quoted spreadsheet values are not leaked."""
    error_details: dict[int, str] = {}
    for row_num, info in row_details.items():
        reason = info.get("reason", "")
        if reason:
            first_line = reason.split("\n")[0]
            clean_reason = re.sub(r"['\"][^'\"]*['\"]", "'***'", first_line)
            error_details[row_num] = clean_reason[:80]
    return error_details


def find_step_click_target(macro: Macro | None, step_id: str) -> tuple[int, int] | None:
    """Return physical (x, y) target if step_id refers to a coordinate-based click step."""
    if macro is None or not step_id:
        return None
    for act in macro.all_actions(include_groups=False):
        if act.id == step_id:
            if act.type == "click" and act.target_mode == "coordinates":
                return (int(act.x), int(act.y))
            return None
    return None


def macro_uses_reserved_hotkey(macro: Macro | None, key_name: str) -> bool:
    """True when any effectively-enabled key step sends the given single hotkey (e.g. 'f11')."""
    if macro is None:
        return False
    target = key_name.strip().lower()

    def _walk(items: list[Any], parent_enabled: bool = True) -> bool:
        for item in items:
            eff = parent_enabled and bool(getattr(item, "enabled", True))
            if not eff:
                continue
            if getattr(item, "type", "") == "group":
                if _walk(getattr(item, "items", []) or [], eff):
                    return True
            elif getattr(item, "type", "") == "key":
                raw = str(getattr(item, "keys", "") or "")
                tokens = [tok.strip().lower() for tok in raw.split("+") if tok.strip()]
                if tokens == [target]:
                    return True
        return False

    return any(_walk(getattr(macro, sec)) for sec in ("setup", "per_row", "cleanup"))
