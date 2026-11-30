"""Client configuration and API-key resolution.

The defaults come from the generated ``_spec`` (the IR's ``runtime`` block), so
all three SDKs share them.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional

from . import _spec
from ._version import __version__
from .errors import ConfigError, UsageError

DEFAULT_BASE_URL = _spec.BASE_URL

API_KEY_ENV = _spec.API_KEY_ENV

#: Seconds httpx may wait on each phase of one attempt (connect, read, write,
#: pool). It bounds a stall, not the whole transfer, and applies per attempt.
DEFAULT_TIMEOUT = _spec.TIMEOUT_SECONDS

#: Retries after the first attempt, so 3 attempts in all.
DEFAULT_MAX_RETRIES = _spec.MAX_RETRIES

#: The longest ``Retry-After`` the client waits out. A longer one raises at once
#: with ``retry_after`` set, so the caller decides whether to wait.
DEFAULT_MAX_RETRY_AFTER = _spec.RETRY_AFTER_CAP_SECONDS

RETRYABLE_STATUS = _spec.RETRY_STATUSES

BACKOFF_BASE = _spec.BACKOFF_BASE_SECONDS

BACKOFF_MAX = _spec.BACKOFF_CAP_SECONDS

USER_AGENT = f"cs2sh-python/{__version__}"


@dataclass(frozen=True)
class ClientConfig:
    """Transport config. Invalid values raise :class:`ConfigError`."""

    api_key: Optional[str] = None
    base_url: str = DEFAULT_BASE_URL
    max_retries: int = DEFAULT_MAX_RETRIES
    timeout: float = DEFAULT_TIMEOUT
    max_retry_after: float = DEFAULT_MAX_RETRY_AFTER
    requests_per_second: Optional[float] = None

    def __post_init__(self) -> None:
        if self.max_retries < 0:
            raise ConfigError(f"max_retries must be >= 0, got {self.max_retries!r}")
        if not self.timeout > 0:
            raise ConfigError(f"timeout must be > 0 seconds, got {self.timeout!r}")
        if not self.max_retry_after >= 0:
            raise ConfigError(f"max_retry_after must be >= 0 seconds, got {self.max_retry_after!r}")


def resolve_api_key(explicit: Optional[str]) -> Optional[str]:
    """The explicit key, else ``CS2SH_API_KEY``. An empty string counts as unset."""
    return explicit or os.environ.get(API_KEY_ENV) or None


def require_api_key(key: Optional[str]) -> str:
    """Return ``key`` or raise :class:`UsageError` (before any request is sent)."""
    if not key:
        raise UsageError(
            "No API key provided. Pass api_key=... to the client or set the "
            f"{API_KEY_ENV} environment variable."
        )
    return key
