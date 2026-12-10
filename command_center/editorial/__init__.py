"""Viral Hook Scorer & Master Editorial Calendar package (Milestone M2, Features F9-F10)."""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_SUBMODULES = frozenset(
    {
        "editorial_calendar",
        "hook_scorer",
    }
)

__all__ = sorted(_LAZY_SUBMODULES)


def __getattr__(name: str) -> Any:
    """Lazily resolve editorial submodules to prevent runpy RuntimeWarnings."""
    if name in _LAZY_SUBMODULES:
        return importlib.import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
