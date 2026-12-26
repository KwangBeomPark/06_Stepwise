"""Macro schema validation and version checks (Section 6)."""

from __future__ import annotations

import math
from typing import Any

from stepwise.core.action_registry import (
    ACTION_REGISTRY,
    IMAGE_ACTION_TYPES,
    VALID_ACTION_TYPES,
)
from stepwise.core.errors import MacroSyntaxError

CURRENT_SCHEMA_VERSION = 1

__all__ = [
    "ACTION_REGISTRY",
    "CURRENT_SCHEMA_VERSION",
    "IMAGE_ACTION_TYPES",
    "VALID_ACTION_TYPES",
    "validate_macro_dict",
]


def _check_float_bound(
    container: dict[str, Any],
    key: str,
    label: str,
    *,
    gt: float | None = None,
    ge: float | None = None,
    le: float | None = None,
    allow_none: bool = True,
) -> float | None:
    if key not in container:
        return None
    value = container[key]
    if value is None:
        if allow_none:
            return None
        raise MacroSyntaxError(f"{label} cannot be null.")
    if isinstance(value, bool):
        raise MacroSyntaxError(f"Invalid {label}: {value}")
    try:
        num = float(value)
    except (ValueError, TypeError) as err:
        raise MacroSyntaxError(f"Invalid {label}: {value}") from err
    if not math.isfinite(num):
        raise MacroSyntaxError(f"Invalid {label}: {value}")
    if gt is not None and not (num > gt):
        raise MacroSyntaxError(f"{label} must be greater than {gt}.")
    if ge is not None and num < ge:
        raise MacroSyntaxError(f"{label} must be >= {ge}.")
    if le is not None and num > le:
        raise MacroSyntaxError(f"{label} must be <= {le}.")
    return num


def _check_int_bound(
    container: dict[str, Any],
    key: str,
    label: str,
    *,
    ge: int | None = None,
    allow_none: bool = True,
) -> int | None:
    if key not in container:
        return None
    value = container[key]
    if value is None:
        if allow_none:
            return None
        raise MacroSyntaxError(f"{label} cannot be null.")
    if isinstance(value, bool):
        raise MacroSyntaxError(f"Invalid {label}: {value}")
    if isinstance(value, float) and not math.isfinite(value):
        raise MacroSyntaxError(f"Invalid {label}: {value}")
    try:
        num = int(value)
    except (ValueError, TypeError, OverflowError) as err:
        raise MacroSyntaxError(f"Invalid {label}: {value}") from err
    if ge is not None and num < ge:
        raise MacroSyntaxError(f"{label} must be >= {ge}.")
    return num


def _validate_condition_bounds(cond: Any, label: str) -> None:
    if cond is None:
        return
    if not isinstance(cond, dict):
        raise MacroSyntaxError(f"{label} must be a JSON object.")
    _check_float_bound(cond, "confidence", f"{label}.confidence", gt=0.0, le=1.0, allow_none=True)
    _check_float_bound(cond, "timeout", f"{label}.timeout", ge=0.0, allow_none=False)


def validate_macro_dict(data: dict[str, Any]) -> None:
    """Validate macro JSON dictionary structure."""
    if not isinstance(data, dict):
        raise MacroSyntaxError("Macro must be a JSON object.")

    version = data.get("schema_version")
    if version is None:
        raise MacroSyntaxError("Missing 'schema_version' in macro file.")
    try:
        ver_int = int(version)
    except (ValueError, TypeError, OverflowError) as err:
        raise MacroSyntaxError(f"Invalid schema_version: {version}") from err

    if ver_int > CURRENT_SCHEMA_VERSION:
        raise MacroSyntaxError(
            f"This macro was created with a newer version of Stepwise (v{ver_int}). "
            "Please update Stepwise to open this file."
        )

    settings = data.get("settings")
    if isinstance(settings, dict):
        _check_float_bound(
            settings, "poll_interval", "settings.poll_interval", gt=0.0, allow_none=True
        )
        _check_float_bound(
            settings,
            "default_wait_before",
            "settings.default_wait_before",
            ge=0.0,
            allow_none=True,
        )
        _check_float_bound(
            settings,
            "image_confidence",
            "settings.image_confidence",
            gt=0.0,
            le=1.0,
            allow_none=True,
        )

    for section_name in ("setup", "per_row", "cleanup"):
        items = data.get(section_name)
        if items is not None:
            if not isinstance(items, list):
                raise MacroSyntaxError(f"Section '{section_name}' must be a list of actions.")
            _validate_items(items, in_group=False)


def _validate_items(items: list[Any], in_group: bool = False) -> None:
    for idx, item in enumerate(items):
        if not isinstance(item, dict):
            raise MacroSyntaxError(f"Action item at index {idx} must be a JSON object.")

        act_type = item.get("type")
        spec = ACTION_REGISTRY.get(str(act_type)) if act_type else None
        if spec is None:
            raise MacroSyntaxError(f"Unknown action type '{act_type}' at item {idx}.")

        _check_float_bound(
            item, "wait_before", f"item[{idx}].wait_before", ge=0.0, allow_none=True
        )

        if spec.is_container:
            if in_group:
                raise MacroSyntaxError("Nested groups are not supported in MVP.")
            child_items = item.get("items")
            if child_items is not None and not isinstance(child_items, list):
                raise MacroSyntaxError(f"Group '{item.get('name', '')}' items must be a list.")
            if child_items:
                _validate_items(child_items, in_group=True)
            continue

        if not spec.allows_guard_verify and (item.get("guard") or item.get("verify")):
            raise MacroSyntaxError(
                f"Image action '{act_type}' cannot have separate Guard or Verify images."
            )

        _validate_condition_bounds(item.get("guard"), f"item[{idx}].guard")
        _validate_condition_bounds(item.get("verify"), f"item[{idx}].verify")

        _check_float_bound(
            item, "confidence", f"item[{idx}].confidence", gt=0.0, le=1.0, allow_none=True
        )
        _check_float_bound(
            item, "timeout", f"item[{idx}].timeout", ge=0.0, allow_none=False
        )

        if act_type == "click":
            t_mode = item.get("target_mode", "coordinates")
            if t_mode not in ("coordinates", "selector"):
                raise MacroSyntaxError(f"Invalid target_mode '{t_mode}' at item {idx}.")
            c_method = item.get("click_method", "hardware")
            if c_method not in ("hardware", "simulate"):
                raise MacroSyntaxError(f"Invalid click_method '{c_method}' at item {idx}.")
            sel = item.get("selector")
            if sel is not None and not isinstance(sel, dict):
                raise MacroSyntaxError(f"Selector at item {idx} must be a JSON object.")
            _check_int_bound(item, "x", f"item[{idx}].x", allow_none=False)
            _check_int_bound(item, "y", f"item[{idx}].y", allow_none=False)
            _check_int_bound(item, "clicks", f"item[{idx}].clicks", ge=1, allow_none=False)
        elif act_type == "click_image":
            _check_int_bound(item, "clicks", f"item[{idx}].clicks", ge=1, allow_none=False)
            _check_int_bound(item, "offset_x", f"item[{idx}].offset_x", allow_none=False)
            _check_int_bound(item, "offset_y", f"item[{idx}].offset_y", allow_none=False)
            _check_float_bound(
                item, "after_found", f"item[{idx}].after_found", ge=0.0, allow_none=False
            )
        elif act_type == "wait_image":
            _check_float_bound(
                item, "after_found", f"item[{idx}].after_found", ge=0.0, allow_none=False
            )
            _check_float_bound(
                item, "stable_for", f"item[{idx}].stable_for", ge=0.0, allow_none=False
            )
        elif act_type == "wait_image_gone":
            _check_float_bound(
                item, "appear_grace", f"item[{idx}].appear_grace", ge=0.0, allow_none=False
            )
            _check_float_bound(
                item, "after_gone", f"item[{idx}].after_gone", ge=0.0, allow_none=False
            )
        elif act_type == "key":
            _check_int_bound(item, "repeat", f"item[{idx}].repeat", ge=1, allow_none=False)
        elif act_type == "wait":
            _check_float_bound(
                item, "seconds", f"item[{idx}].seconds", ge=0.0, allow_none=False
            )
        elif act_type == "window_set_bounds":
            if "window_maximize" in item and not isinstance(item["window_maximize"], bool):
                raise MacroSyntaxError(
                    f"item[{idx}].window_maximize must be a boolean."
                )
            is_max = bool(item.get("window_maximize", False))
            _check_int_bound(item, "window_x", f"item[{idx}].window_x", allow_none=False)
            _check_int_bound(item, "window_y", f"item[{idx}].window_y", allow_none=False)
            _check_int_bound(
                item,
                "window_width",
                f"item[{idx}].window_width",
                ge=None if is_max else 1,
                allow_none=False,
            )
            _check_int_bound(
                item,
                "window_height",
                f"item[{idx}].window_height",
                ge=None if is_max else 1,
                allow_none=False,
            )
