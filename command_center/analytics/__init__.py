"""Growth Analytics & Attribution Optimizer package (Milestone M2, Features F6-F8)."""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_SUBMODULES = frozenset(
    {
        "content_optimizer",
        "growth_tracker",
        "harvest_metrics",
    }
)

__all__ = sorted(_LAZY_SUBMODULES)


def __getattr__(name: str) -> Any:
    """Lazily resolve analytics submodules to prevent runpy RuntimeWarnings."""
    if name in _LAZY_SUBMODULES:
        return importlib.import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
