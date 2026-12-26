"""Centralized action type metadata registry (Single Source of Truth)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ActionSpec:
    """Declarative capabilities and category metadata for a Stepwise action type."""

    action_type: str
    is_image_action: bool = False
    allows_guard_verify: bool = True
    is_container: bool = False


ACTION_REGISTRY: dict[str, ActionSpec] = {
    "click": ActionSpec("click"),
    "click_image": ActionSpec("click_image", is_image_action=True, allows_guard_verify=False),
    "type_text": ActionSpec("type_text"),
    "key": ActionSpec("key"),
    "wait": ActionSpec("wait"),
    "wait_image": ActionSpec("wait_image", is_image_action=True, allows_guard_verify=False),
    "wait_image_gone": ActionSpec(
        "wait_image_gone", is_image_action=True, allows_guard_verify=False
    ),
    "window_set_bounds": ActionSpec("window_set_bounds"),
    "group": ActionSpec("group", allows_guard_verify=False, is_container=True),
}

VALID_ACTION_TYPES: frozenset[str] = frozenset(ACTION_REGISTRY)
IMAGE_ACTION_TYPES: frozenset[str] = frozenset(
    spec.action_type for spec in ACTION_REGISTRY.values() if spec.is_image_action
)
