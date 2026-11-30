"""Item-list chunking: normalize, split, fold, and merge (conformance rules R6-R13).

Plain functions, shared by the sync and async engines. The engine sends the
chunks one after another and calls these to decide what each result means.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Sequence
from typing import Any, Optional

from . import _spec
from ._operation import Chunking
from .errors import ApiError, UsageError

__all__ = [
    "EMPTY_ITEMS_MESSAGE",
    "normalize_items",
    "iter_chunks",
    "folded_item_errors",
    "merge_chunks",
]

EMPTY_ITEMS_MESSAGE = "items must contain at least one non-empty market_hash_name"

#: Unicode White_Space, the set Go's strings.TrimSpace (the server) trims (R6).
#: str.strip() alone would also strip U+001C to U+001F.
WHITE_SPACE = (
    "\t\n\v\f\r \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006"
    "\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
)


def normalize_items(items: Optional[Iterable[str]]) -> list[str]:
    """Trim, drop empties, and dedupe in first-seen order (R6).

    A bare ``str`` raises ``TypeError``: iterating it would request each
    character. A list that is empty after this raises :class:`UsageError`.
    """
    if isinstance(items, str):
        raise TypeError("items must be a list of market_hash_name strings, not a single str")
    seen: set[str] = set()
    out: list[str] = []
    for raw in items or ():
        name = raw.strip(WHITE_SPACE)
        if not name or name in seen:
            continue
        seen.add(name)
        out.append(name)
    if not out:
        raise UsageError(EMPTY_ITEMS_MESSAGE)
    return out


def iter_chunks(seq: Sequence[str], size: int) -> Iterator[list[str]]:
    """Fresh chunks of at most ``size`` items, in order (R7)."""
    if size <= 0:
        raise ValueError("size must be a positive integer")
    for start in range(0, len(seq), size):
        yield list(seq[start : start + size])


def folded_item_errors(
    err: ApiError, chunk: Sequence[str], chunking: Chunking
) -> Optional[list[Any]]:
    """The per-item errors a chunk failure folds into, or ``None`` when it does not fold (R11).

    A 400 ``validation_error`` or a 404 ``not_found`` folds when ``details.errors``
    is a non-empty array or the message carries the all-invalid / all-missing
    marker. Its errors are ``details.errors``, else one synthesized
    ``{item, code, message}`` per chunk item with the operation's code.
    """
    if err.status == _spec.FOLD_VALIDATION_STATUS and err.code == _spec.FOLD_VALIDATION_ERROR:
        marker, code = _spec.FOLD_VALIDATION_MARKER, chunking.invalid_code
    elif err.status == _spec.FOLD_NOT_FOUND_STATUS and err.code == _spec.FOLD_NOT_FOUND_ERROR:
        marker, code = _spec.FOLD_NOT_FOUND_MARKER, chunking.missing_code
    else:
        return None
    details = err.details if isinstance(err.details, dict) else {}
    listed = details.get("errors")
    if isinstance(listed, list) and listed:
        return [dict(entry) if isinstance(entry, dict) else entry for entry in listed]
    if marker not in (err.message or ""):
        return None
    return [{"item": item, "code": code, "message": err.message} for item in chunk]


def merge_chunks(
    parts: Sequence[dict[str, Any]], errors: list[Any], chunking: Chunking
) -> dict[str, Any]:
    """Merge the bodies of the successful chunks, in chunk order (R8-R10).

    Top-level fields come from the first chunk; ``items`` maps are merged per
    ``chunking.merge``; ``errors`` is the given list (each successful chunk's
    errors and each folded chunk's errors, in chunk order), left out when empty.
    """
    merged: dict[str, Any] = dict(parts[0])
    items: dict[str, Any] = {}
    for part in parts:
        part_items = part.get("items")
        if not isinstance(part_items, dict):
            continue
        for name, entry in part_items.items():
            if name in items:
                entry = _merge_entry(items[name], entry, chunking)
            items[name] = entry
    merged["items"] = items
    if errors:
        merged["errors"] = errors
    else:
        merged.pop("errors", None)
    return merged


def _empty(value: Any) -> bool:
    return value is None or (isinstance(value, (list, dict)) and not value)


def _merge_entry(earlier: Any, later: Any, chunking: Chunking) -> Any:
    """Two chunks returned the same item key.

    ``overwrite``: the later entry wins (R9). ``variants``: when the earlier
    entry's base series is empty, every field but ``variants`` comes from the
    later entry; then the ``variants`` maps are unioned, the earlier entry
    winning a shared key (R10).
    """
    if chunking.merge != "variants" or not isinstance(earlier, dict) or not isinstance(later, dict):
        return later
    field = chunking.base_series_field or ""
    base = later if _empty(earlier.get(field)) else earlier
    merged = {key: value for key, value in base.items() if key != "variants"}
    earlier_variants = earlier.get("variants")
    later_variants = later.get("variants")
    if isinstance(earlier_variants, dict) or isinstance(later_variants, dict):
        variants = dict(earlier_variants) if isinstance(earlier_variants, dict) else {}
        if isinstance(later_variants, dict):
            for key, value in later_variants.items():
                variants.setdefault(key, value)
        merged["variants"] = variants
    return merged
