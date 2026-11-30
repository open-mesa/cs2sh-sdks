"""Optional pandas helper (import-guarded).

:func:`to_dataframe` builds a DataFrame from the same rows table as
:func:`cs2sh.helpers.to_rows`, so its columns are the table's columns, in the
same order, even when the response has no rows. This module imports cleanly
with no pandas installed; only the function needs it, and raises an
:class:`ImportError` naming the ``cs2sh[pandas]`` extra.

It is not imported by :mod:`cs2sh`, so the base install stays pandas-free::

    from cs2sh.pandas import to_dataframe
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .helpers import _flatten

if TYPE_CHECKING:
    import pandas as pd

__all__ = ["to_dataframe"]


def _require_pandas() -> Any:
    """Import and return the ``pandas`` module, or raise a helpful ImportError."""
    try:
        import pandas as pd
    except ImportError as exc:  # pragma: no cover - only hit without the extra
        raise ImportError(
            "pandas is required for this helper: install it with pip install 'cs2sh[pandas]'"
        ) from exc
    return pd


def to_dataframe(response: Any) -> pd.DataFrame:
    """One DataFrame row per :func:`~cs2sh.helpers.to_rows` row, with the table's columns.

    Timestamps stay strings; convert with ``pd.to_datetime(df[col], utc=True)``
    when needed. An unsupported response raises
    :class:`~cs2sh.errors.UsageError`, as :func:`~cs2sh.helpers.to_rows` does.
    """
    pandas = _require_pandas()
    columns, rows = _flatten(response)
    frame: pd.DataFrame = pandas.DataFrame(rows, columns=columns)
    return frame
