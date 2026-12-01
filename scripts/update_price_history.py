#!/usr/bin/env python3
"""Record today's prices in the price history and mark recent price drops.

The history only stores changes: each product maps to a list of
[date, price] pairs, starting with the first day it was seen. Products that
disappear keep their history, in case they come back.

Products whose latest change was a drop within --drop-days get a
"drop": {"was": old_price, "since": date} field in the products file, which
the page shows as a badge.
"""

import argparse
import json
import os
from datetime import date, timedelta


def load_history(path):
    if not os.path.exists(path):
        return {"prices": {}}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def record(history, products, today):
    """Add today's prices to history; return how many products changed price."""
    prices = history.setdefault("prices", {})
    changed = 0
    for p in products:
        if p.get("price") is None:
            continue
        entries = prices.setdefault(p["nr"], [])
        if not entries:
            entries.append([today, p["price"]])
        elif entries[-1][1] != p["price"]:
            if entries[-1][0] == today:
                entries[-1][1] = p["price"]  # a second run on the same day
            else:
                entries.append([today, p["price"]])
            changed += 1
    history["updatedAt"] = today
    return changed


def mark_drops(products, history, today, drop_days):
    cutoff = (date.fromisoformat(today) - timedelta(days=drop_days)).isoformat()
    marked = 0
    for p in products:
        p.pop("drop", None)
        entries = history["prices"].get(p["nr"], [])
        if len(entries) < 2:
            continue
        (_, before), (since, now) = entries[-2], entries[-1]
        if now < before and since >= cutoff:
            p["drop"] = {"was": before, "since": since}
            marked += 1
    return marked


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--products", default="data/products.json")
    ap.add_argument("--history", default="price_history.json")
    ap.add_argument("--drop-days", type=int, default=30,
                    help="how long a price drop is shown (default 30 days)")
    ap.add_argument("--today", default=date.today().isoformat(), help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    with open(args.products, encoding="utf-8") as f:
        data = json.load(f)
    history = load_history(args.history)
    known = len(history.get("prices", {}))

    changed = record(history, data["products"], args.today)
    drops = mark_drops(data["products"], history, args.today, args.drop_days)

    for path, obj in ((args.history, history), (args.products, data)):
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)

    print(f"History: {known} products before, {len(history['prices'])} now, "
          f"{changed} price changes today, {drops} recent drops marked")


if __name__ == "__main__":
    main()
