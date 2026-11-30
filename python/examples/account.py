#!/usr/bin/env python3
"""Read what the calling key can do: plan, key type, limits, live allowance."""

from __future__ import annotations

import os

from cs2sh import Client, NotFoundError


def main() -> None:
    if not os.environ.get("CS2SH_API_KEY"):
        print("set CS2SH_API_KEY to run this example")
        return
    with Client() as client:
        try:
            account = client.account()
        except NotFoundError:
            print("GET /v1/account is not deployed on this server yet")
            return

    print(f"plan = {account.plan}")
    print(f"key  = {account.key.type}  expires_at={account.key.expires_at or '-'}")
    rps = account.limits.requests_per_second
    print(f"requests_per_second = {rps if rps is not None else 'unlimited'}")
    for name, per_minute in sorted((account.limits.live_requests_per_minute or {}).items()):
        allowance = (account.live or {}).get(name)
        left = f"{allowance.remaining} left until {allowance.resets_at}" if allowance else "-"
        print(f"  live {name:<24} {per_minute:g}/min  {left}")
    if account.live_demo is not None:
        print(f"live demo allowance: {account.live_demo}")


if __name__ == "__main__":
    main()
