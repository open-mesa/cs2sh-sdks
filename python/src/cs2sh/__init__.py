"""cs2sh: official Python client for the cs2.sh CS2 skin-pricing data API.

The public API lives at ``https://api.cs2.sh``; get a key from the dashboard at
``https://cs2.sh`` (paid ``cs2_...``) or a Discord trial (``demo_...``).

Quickstart::

    from cs2sh import Client

    with Client(api_key="cs2_...") as client:
        prices = client.prices.latest(["AK-47 | Redline (Field-Tested)"])
        print(prices.items)

Every model (``cs2sh.models``), request TypedDict (``cs2sh.params``) and enum
alias (``cs2sh.enums``) is generated from the SDK spec and re-exported here.
The optional pandas helper lives in :mod:`cs2sh.pandas`
(``pip install 'cs2sh[pandas]'``) and is imported separately so the base
install carries no pandas dependency.
"""

from __future__ import annotations

from . import enums, models, params
from ._base import ResponseMeta
from ._spec import LiveFollowResponse
from ._version import __version__
from .client import AsyncClient, Client
from .config import DEFAULT_BASE_URL, ClientConfig
from .enums import *  # noqa: F403
from .errors import (
    ApiError,
    AuthenticationError,
    ConfigError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitError,
    ServerError,
    TransportError,
    UsageError,
    ValidationError,
)
from .helpers import (
    PriceEntry,
    best_ask,
    best_ask_entry,
    best_bid,
    best_bid_entry,
    get_variant,
    rows_to_csv,
    to_csv,
    to_rows,
)
from .models import *  # noqa: F403
from .orderbook import (
    DepthWithin,
    LadderFill,
    cost_to_buy,
    depth_within,
    mid,
    proceeds_to_sell,
    spread,
    spread_pct,
)
from .params import *  # noqa: F403

__all__ = [
    "__version__",
    # Clients and configuration
    "Client",
    "AsyncClient",
    "ClientConfig",
    "DEFAULT_BASE_URL",
    "ResponseMeta",
    "LiveFollowResponse",
    # Errors
    "ApiError",
    "ValidationError",
    "AuthenticationError",
    "PermissionDeniedError",
    "NotFoundError",
    "RateLimitError",
    "ServerError",
    "TransportError",
    "UsageError",
    "ConfigError",
    # Helpers
    "PriceEntry",
    "best_ask",
    "best_bid",
    "best_ask_entry",
    "best_bid_entry",
    "get_variant",
    "to_rows",
    "to_csv",
    "rows_to_csv",
    # Orderbook math
    "DepthWithin",
    "LadderFill",
    "mid",
    "spread",
    "spread_pct",
    "depth_within",
    "cost_to_buy",
    "proceeds_to_sell",
]
__all__ += enums.__all__
__all__ += models.__all__
__all__ += params.__all__
