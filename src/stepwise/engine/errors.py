"""Stepwise exception hierarchy (re-exported from stepwise.core.errors for compatibility)."""

from __future__ import annotations

from stepwise.core.errors import (
    AbortRequested,
    MacroSyntaxError,
    PreflightError,
    ScreenUnavailableError,
    StepFailure,
    StepwiseError,
)

__all__ = [
    "AbortRequested",
    "MacroSyntaxError",
    "PreflightError",
    "ScreenUnavailableError",
    "StepFailure",
    "StepwiseError",
]
