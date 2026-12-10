"""Cross-Ecosystem Compliance Auditor & Universal Locked Publisher package (Milestone M3, Features F12-F13)."""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_SUBMODULES = frozenset(
    {
        "ecosystem_auditor",
        "universal_locked_publish",
    }
)

__all__ = sorted(_LAZY_SUBMODULES)


def __getattr__(name: str) -> Any:
    """Lazily resolve compliance submodules to prevent runpy RuntimeWarnings."""
    if name in _LAZY_SUBMODULES:
        return importlib.import_module(f".{name}", __name__)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
