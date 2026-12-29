# cs2sh: Python client for the cs2.sh CS2 price API

Python package `cs2sh`, a client for the cs2.sh CS2 skin price API at
`https://api.cs2.sh`, with prices from Youpin, BUFF, CSFloat, Steam, Skinport, C5Game, CS.MONEY, and LIS-SKINS.

## Install

```bash
pip install cs2sh
pip install "cs2sh[pandas]"   # with the pandas helper
```

## Quickstart

```python
from cs2sh import Client, best_ask

ITEM = "AK-47 | Redline (Field-Tested)"

with Client() as client:  # api_key is read from CS2SH_API_KEY when omitted
    resp = client.prices.latest([ITEM])
    item = resp.items.get(ITEM)
    if item is None:
        print(f"no latest data for {ITEM!r}")
    else:
        print(item.market_hash_name)
        for source in ("csfloat", "youpin", "buff", "csmoney", "lisskins"):
            print(f"  {source:<9} ask = {best_ask(item, source)}")
```

## Marketplace prices

`csmoney` returns the lowest Market listing and the Instant Sell price.
`lisskins` returns the lowest listing and the listing count.
The best ask and bid helpers exclude CS.MONEY Trade by default.
Use `best_ask(item, "csmoney_trade")` for an ask in trade balance.

`client.live.csmoney` provides [live Market and trade bot listings](https://cs2.sh/docs/live-csmoney),
listing details, and trade-in status.

```python
with Client() as client:
    result = client.live.csmoney.bot_listings(market_hash_name=ITEM)
    print(result.data.listings)
```

`client.steam_fx()` and `client.steam_fx_history()` return [Steam exchange rates](https://cs2.sh/docs/fx-steam).

## Examples

- [quickstart.py](https://github.com/open-mesa/cs2sh-sdks/blob/main/python/examples/quickstart.py): the latest ask for one item on CSFloat, Youpin, BUFF, CS.MONEY, and LIS-SKINS
- [price_watch.py](https://github.com/open-mesa/cs2sh-sdks/blob/main/python/examples/price_watch.py): poll the latest prices of a watchlist and print each change
- [price_history_export.py](https://github.com/open-mesa/cs2sh-sdks/blob/main/python/examples/price_history_export.py): OHLC price history and BUFF float and fade history to CSV
- [archive_sales.py](https://github.com/open-mesa/cs2sh-sdks/blob/main/python/examples/archive_sales.py): CSFloat and Steam sale history beside archive prices, to CSV
- [sales_pages.py](https://github.com/open-mesa/cs2sh-sdks/blob/main/python/examples/sales_pages.py): page through recent CSFloat sales of one item, to CSV
- [live_follow.py](https://github.com/open-mesa/cs2sh-sdks/blob/main/python/examples/live_follow.py): a live CSFloat listings call, then its follow-up queries
- [orderbook_depth.py](https://github.com/open-mesa/cs2sh-sdks/blob/main/python/examples/orderbook_depth.py): Steam orderbook snapshots and the latest depth, to CSV
- [doppler_phases.py](https://github.com/open-mesa/cs2sh-sdks/blob/main/python/examples/doppler_phases.py): the latest price of each Doppler phase of one item, to CSV
- [liquidity.py](https://github.com/open-mesa/cs2sh-sdks/blob/main/python/examples/liquidity.py): every item's liquidity, to CSV
- [schema_export.py](https://github.com/open-mesa/cs2sh-sdks/blob/main/python/examples/schema_export.py): the item schema's counts, and its knives to CSV
- [account.py](https://github.com/open-mesa/cs2sh-sdks/blob/main/python/examples/account.py): the calling key's plan, limits and live allowance

## Links

- Documentation: https://cs2.sh/docs
- Docs on GitHub: https://github.com/open-mesa/cs2-price-api
- Full docs as text: https://cs2.sh/llms-full.txt
- OpenAPI spec: https://cs2.sh/openapi.yaml
- Pricing: https://cs2.sh/pricing

Try the API: sign up at https://cs2.sh, open a demo key ticket in the [cs2.sh Discord](https://discord.gg/5AJemzwBtq) and enter the account ID from your dashboard for a free 24-hour demo key that can call every endpoint.

## License

MIT. See `LICENSE`.
