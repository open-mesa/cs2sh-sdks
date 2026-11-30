# cs2sh

Python package `cs2sh`, a client for the cs2.sh API at `https://api.cs2.sh`.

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
        print(f"  csfloat   ask = {best_ask(item, 'csfloat')}")
        print(f"  youpin    ask = {best_ask(item, 'youpin')}")
        print(f"  buff      ask = {best_ask(item, 'buff')}")
```

## Links

- Documentation: https://cs2.sh/docs
- Full docs as text: https://cs2.sh/llms-full.txt
- OpenAPI spec: https://cs2.sh/openapi.yaml
- Changelog: https://github.com/open-mesa/cs2sh-sdks/blob/main/CHANGELOG.md

The live, sales and account routes are not yet in the public API docs.

## License

MIT. See `LICENSE`.
