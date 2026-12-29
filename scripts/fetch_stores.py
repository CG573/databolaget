#!/usr/bin/env python3
"""Fetch which products each Systembolaget store carries.

Writes one file per store, <out-dir>/<storeId>.json, holding the store's
product numbers, plus <out-dir>/index.json listing every store (name, city,
how many products, when its list was last fetched) for the page's picker.

Stores not fetched in this run keep their previous file. Fetching all 455
stores takes about 5.5 hours, so instead of one weekly run the nightly run
fetches a few chosen stores plus the seventh of the rest with the oldest lists
(--rotate 7): every store is refreshed about once a week, without any run
getting near GitHub's 6 hour limit, and stores missed by a failed run are
first in line the next night.
"""

import argparse
import json
import math
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from fetch_products import WORKERS, ApiError, Client, fetch_all

STORES_URL = "v1/site/stores"
# A store's list may be a few products short if the assortment changes mid-run.
MIN_SHARE = 0.995
# The run fails if more than this share of the requested stores fail.
MAX_FAILED_SHARE = 0.1


def store_params(store_id):
    return {"storeId": store_id, "isInStoreAssortmentSearch": "true"}


def tidy_city(city):
    """'UPPLANDS VÄSBY' -> 'Upplands Väsby'."""
    return " ".join(w.capitalize() if w.isupper() else w for w in (city or "").split())


def fetch_store(client, store_id, pool, log=print):
    """Return (sorted product numbers, the count the API reported)."""
    products, total = fetch_all(client, log=lambda *_: None, base=store_params(store_id), pool=pool)
    numbers = sorted({p["productNumber"] for p in products if p.get("productNumber")})
    if total and len(numbers) < total * MIN_SHARE:
        raise ApiError(f"store {store_id}: got {len(numbers)} of {total} products")
    return numbers, total


def fetched_at(path):
    """When a store or stock file was fetched, as its ISO timestamp, or "" if
    there is no file. Sorts oldest first, with never fetched before that."""
    if not os.path.exists(path):
        return ""
    with open(path, encoding="utf-8") as f:
        return json.load(f)["fetchedAt"]


def oldest(ids, parts, out_dir):
    """The 1/`parts` of the stores whose lists are oldest, so `parts`
    successful runs cover every store once."""
    if parts < 1:
        return []
    by_age = sorted(ids, key=lambda s: (fetched_at(os.path.join(out_dir, f"{s}.json")), s))
    return by_age[:math.ceil(len(by_age) / parts)]


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, path)


def build_index(stores, out_dir, featured):
    index = []
    for s in stores:
        entry = {
            "id": s["siteId"],
            "name": s.get("alias") or s.get("address") or s["siteId"],
            "address": s.get("address"),
            "city": tidy_city(s.get("city")),
            "county": s.get("county"),
            "featured": s["siteId"] in featured,
            "count": None,
            "fetchedAt": None,
        }
        path = os.path.join(out_dir, f"{s['siteId']}.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            entry["count"] = len(data["products"])
            entry["fetchedAt"] = data["fetchedAt"]
        index.append(entry)
    index.sort(key=lambda e: (not e["featured"], e["city"], e["name"]))
    return index


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--stores", default="",
                    help='comma-separated store ids to fetch, or "all"')
    ap.add_argument("--rotate", type=int, default=0, metavar="N",
                    help="also fetch the 1/N of the other stores with the oldest lists")
    ap.add_argument("--featured", default="",
                    help="comma-separated store ids to list first on the page")
    ap.add_argument("--out-dir", default="data/stores")
    ap.add_argument("--workers", type=int, default=WORKERS)
    args = ap.parse_args(argv)

    key = os.environ.get("SB_API_KEY")
    if not key:
        sys.exit("SB_API_KEY is not set")
    client = Client(key)
    os.makedirs(args.out_dir, exist_ok=True)

    try:
        stores = [s for s in client.get(STORES_URL) if s.get("siteId") and s.get("isActive", True)]
    except ApiError as e:
        sys.exit(f"Couldn't list stores: {e}")
    known = {s["siteId"] for s in stores}

    if args.stores == "all":
        wanted = sorted(known)
    else:
        wanted = [s.strip() for s in args.stores.split(",") if s.strip()]
        unknown = [s for s in wanted if s not in known]
        if unknown:
            sys.exit(f"Unknown store ids: {', '.join(unknown)}")
    if args.rotate:
        wanted += oldest(known - set(wanted), args.rotate, args.out_dir)
    if not wanted:
        sys.exit("No stores to fetch; give --stores and/or --rotate")
    featured = {s.strip() for s in args.featured.split(",") if s.strip()}

    print(f"Fetching {len(wanted)} of {len(stores)} stores")
    failed = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for i, store_id in enumerate(wanted, 1):
            try:
                numbers, total = fetch_store(client, store_id, pool)
            except ApiError as e:
                if "refused the key" in str(e):
                    sys.exit(f"Fetch failed: {e}")
                failed.append(store_id)
                print(f"  [{i}/{len(wanted)}] {store_id}: FAILED, keeping the previous list ({e})")
                continue
            write_json(os.path.join(args.out_dir, f"{store_id}.json"), {
                "id": store_id,
                "fetchedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "products": numbers,
            })
            print(f"  [{i}/{len(wanted)}] {store_id}: {len(numbers)} of {total} products")

    index = build_index(stores, args.out_dir, featured)
    write_json(os.path.join(args.out_dir, "index.json"), index)
    with_lists = sum(1 for e in index if e["count"] is not None)
    print(f"Index: {len(index)} stores, {with_lists} with product lists; {len(failed)} failed this run")

    if len(failed) > len(wanted) * MAX_FAILED_SHARE:
        sys.exit(f"Too many stores failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
