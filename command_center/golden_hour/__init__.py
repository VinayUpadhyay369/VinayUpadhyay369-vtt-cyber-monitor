"""Executable Golden Hour Radar & Native firstComment package (Milestone M2, Feature F11)."""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_SUBMODULES = frozenset(
    {
        "golden_hour_radar",
    }
)

__all__ = sorted(_LAZY_SUBMODULES)


def __getattr__(name: str) -> Any:
    """Lazily resolve golden_hour submodules to prevent runpy RuntimeWarnings."""
    if name in _LAZY_SUBMODULES:
        return importlib.import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
