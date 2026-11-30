#!/usr/bin/env python3
"""A structured live CSFloat listings call, then ``live.follow`` on its queries.

Live responses carry ready-made follow-up queries (``{path, body}``): each
option of an ``*_options`` call has a ``query``, and each listing row has a
``detail_query``. ``client.live.follow(query)`` sends one and returns the
matching structured response, so a caller never builds those bodies by hand.
"""

from __future__ import annotations

import os

from cs2sh import (
    Client,
    LiveListingDetailResponse,
    LiveListingsResponse,
    NotFoundError,
    PermissionDeniedError,
)

ITEM = "AK-47 | Redline (Field-Tested)"


def main() -> None:
    if not os.environ.get("CS2SH_API_KEY"):
        print("set CS2SH_API_KEY to run this example")
        return
    with Client() as client:
        try:
            options = client.live.csfloat.listings_options(field="listing_type")
            labels = [option.label for option in options.options]
            print(f"listing_type choices: {', '.join(labels)}")
            buy_now = next((o for o in options.options if o.label == "buy_now"), None)
            if buy_now is None:
                print("no buy_now option offered")
                return

            # The option's query selects buy_now; add the item and follow it.
            body = {**buy_now.query.body, "market_hash_name": ITEM}
            listings = client.live.follow({"path": buy_now.query.path, "body": body})
            if not isinstance(listings, LiveListingsResponse):
                print(f"unexpected response: {type(listings).__name__}")
                return
            rows = listings.data.listings
            print(f"{len(rows)} live buy_now listings for {ITEM!r}")
            for row in rows[:5]:
                print(f"  {row.id}  {row.price} {row.currency}  float={row.item.float_}")

            first = next((row for row in rows if row.detail_query is not None), None)
            if first is None or first.detail_query is None:
                return
            detail = client.live.follow(first.detail_query)
            if isinstance(detail, LiveListingDetailResponse):
                print(f"followed detail_query for listing {first.id}: {detail.operation}")
        except NotFoundError:
            print("/v1/live is not deployed on this server yet")
        except PermissionDeniedError as exc:
            print(f"live calls were rejected for this key: {exc}")


if __name__ == "__main__":
    main()
