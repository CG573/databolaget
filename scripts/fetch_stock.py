#!/usr/bin/env python3
"""Fetch how many of each product Systembolaget's stores have on the shelf.

The stock API only answers one product in one store per request, and every
store's whole list would be about 826,000 requests. So each night this
fetches every product for a few chosen stores (--full) and each other store's
--top best products by APK, which is what the page shows first.

Reads the product file (for APK and the internal product ids the stock API
wants) and the store lists from fetch_stores.py. Writes
<out-dir>/<storeId>.stock.json as {id, fetchedAt, full, stock: {nr: count}}.
A store that fails keeps no stock file this run rather than a partial one.
Each file is written as soon as its store is done, and the stores with the
oldest counts go first, so the run can be cut short without losing anything
and the stores it didn't reach are first in line the next night.
"""

import argparse
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from fetch_products import WORKERS, ApiError, Client
from fetch_stores import fetched_at

STOCK_URL = "v1/stockbalance/store/{store}/{product}/"
# A store's counts are dropped if more than this share of its lookups fail.
MAX_FAILED_SHARE = 0.05


def pick_products(store_numbers, products, top=None):
    """The products to look up in a store: all it carries, or with `top`, the
    `top` with the best APK (deposit included), skipping ones sold out
    everywhere. Returns [(nr, productId)]."""
    carried = [products[nr] for nr in store_numbers if nr in products and products[nr].get("id")]
    if top is not None:
        carried = [p for p in carried if not p.get("outOfStock")]
        carried.sort(key=lambda p: p.get("apkDeposit") or 0, reverse=True)
        carried = carried[:top]
    return [(p["nr"], p["id"]) for p in carried]


def fetch_store_stock(client, store_id, wanted, pool):
    """Return {nr: count} for the products in `wanted` the store stocks."""
    def one(item):
        nr, pid = item
        try:
            body = client.get(STOCK_URL.format(store=store_id, product=pid))
        except ApiError as e:
            if "refused the key" in str(e):
                raise
            return nr, None
        if not body.get("isInStoreAssortment"):
            return nr, 0
        return nr, int(body.get("stock") or 0)

    stock, failed = {}, 0
    for nr, n in pool.map(one, wanted):
        if n is None:
            failed += 1
        else:
            stock[nr] = n
    if failed > len(wanted) * MAX_FAILED_SHARE:
        raise ApiError(f"store {store_id}: {failed} of {len(wanted)} lookups failed")
    return stock


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--products", required=True, help="products.json from fetch_products.py")
    ap.add_argument("--stores-dir", required=True, help="store lists from fetch_stores.py")
    ap.add_argument("--full", default="", help="comma-separated store ids to fetch every product for")
    ap.add_argument("--top", type=int, default=100, help="products per other store, best APK first; 0 for none")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--workers", type=int, default=WORKERS)
    args = ap.parse_args(argv)

    key = os.environ.get("SB_API_KEY")
    if not key:
        sys.exit("SB_API_KEY is not set")
    client = Client(key)
    os.makedirs(args.out_dir, exist_ok=True)

    with open(args.products, encoding="utf-8") as f:
        products = {p["nr"]: p for p in json.load(f)["products"]}
    if not any(p.get("id") for p in products.values()):
        sys.exit("The product file has no product ids; it's from before fetch_products.py kept them")

    with open(os.path.join(args.stores_dir, "index.json"), encoding="utf-8") as f:
        store_ids = [s["id"] for s in json.load(f) if s.get("count") is not None]
    full = {s.strip() for s in args.full.split(",") if s.strip()}
    # The full stores first, then the oldest counts (see the top of the file).
    store_ids.sort(key=lambda s: (
        s not in full, fetched_at(os.path.join(args.stores_dir, f"{s}.stock.json")), s))

    jobs = []
    for store_id in store_ids:
        if store_id not in full and args.top <= 0:
            continue
        with open(os.path.join(args.stores_dir, f"{store_id}.json"), encoding="utf-8") as f:
            numbers = json.load(f)["products"]
        wanted = pick_products(numbers, products, None if store_id in full else args.top)
        jobs.append((store_id, wanted))
    total = sum(len(w) for _, w in jobs)
    print(f"Fetching stock for {len(jobs)} stores, {total} lookups")

    failed = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for i, (store_id, wanted) in enumerate(jobs, 1):
            try:
                stock = fetch_store_stock(client, store_id, wanted, pool)
            except ApiError as e:
                if "refused the key" in str(e):
                    sys.exit(f"Fetch failed: {e}")
                failed.append(store_id)
                print(f"  [{i}/{len(jobs)}] {store_id}: FAILED ({e})")
                continue
            write_json(os.path.join(args.out_dir, f"{store_id}.stock.json"), {
                "id": store_id,
                "fetchedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "full": store_id in full,
                "stock": stock,
            })
            in_stock = sum(1 for n in stock.values() if n > 0)
            print(f"  [{i}/{len(jobs)}] {store_id}: {in_stock} of {len(wanted)} in stock")

    print(f"Done; {len(failed)} stores failed")
    if len(failed) > len(jobs) * 0.1:
        sys.exit(f"Too many stores failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
