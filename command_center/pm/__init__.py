"""Program Manager Core & Runway Watchdog package (Milestone M1, Features F1-F5)."""

from __future__ import annotations

import importlib
from typing import Any

_LAZY_SUBMODULES = frozenset(
    {
        "buffer_client",
        "program_dashboard",
        "publish_mutex",
        "runway_watchdog",
        "staging_promoter",
    }
)

_BUFFER_CLIENT_EXPORTS = frozenset(
    {
        "AST_TZ",
        "COMPANY_CHANNEL_ID",
        "DEFAULT_ORG_ID",
        "PERSONAL_CHANNEL_ID",
        "BufferAPIError",
        "BufferAuthError",
        "BufferClient",
        "BufferRateLimitError",
        "BufferUploadError",
    }
)

__all__ = sorted(_LAZY_SUBMODULES | _BUFFER_CLIENT_EXPORTS)


def __getattr__(name: str) -> Any:
    """Lazily resolve PM submodules and re-exports to prevent runpy RuntimeWarnings."""
    if name in _LAZY_SUBMODULES:
        return importlib.import_module(f".{name}", __name__)
    if name in _BUFFER_CLIENT_EXPORTS:
        mod = importlib.import_module(".buffer_client", __name__)
        return getattr(mod, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
