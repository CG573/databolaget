#!/usr/bin/env python3
"""Fetch Systembolaget's full assortment and write a slim JSON file for the site.

The search API caps every query at 9,990 results, so a single query
silently truncates the assortment. We work around that by splitting the price
range in half until every slice is under the cap, paging through each slice and
deduplicating by product number.

Needs the API subscription key in the SB_API_KEY environment variable.
"""

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

API_BASE = "https://api-extern.systembolaget.se/sb-api-ecommerce/"
API_URL = API_BASE + "v2/productsearch/search"
PAGE_SIZE = 30
RESULT_CAP = 9_990           # results one query can page through (333 pages of 30)
SLICE_TARGET = 9_000         # keep slices comfortably under the cap
# The price filter only accepts whole kronor; a decimal bound (even "10.0") is
# silently ignored. Both bounds are inclusive.
PRICE_MIN, PRICE_MAX = 0, 1_000_000
REQUEST_DELAY = 0.2          # seconds each worker waits before a request, to be polite
WORKERS = 4                  # concurrent requests; keep it small, it's a public API
MIN_PRODUCTS = 20_000        # fewer than this means something went wrong

# Fields the site uses, mapped from the API's names to ours.
FIELDS = {
    "productNumber": "nr",
    "productId": "id",  # internal id, needed for per-store stock lookups
    "productNameBold": "bold",
    "productNameThin": "thin",
    "categoryLevel1": "cat1",
    "categoryLevel2": "cat2",
    "categoryLevel3": "cat3",
    "packagingLevel1": "pack",
    "country": "country",
    "volume": "vol",
    "alcoholPercentage": "abv",
    "price": "price",
    "recycleFee": "deposit",
    "assortment": "assortment",
    "grapes": "grapes",
    "isCompletelyOutOfStock": "outOfStock",
}


class ApiError(RuntimeError):
    pass


class Client:
    def __init__(self, key, delay=REQUEST_DELAY, retries=4):
        self.key = key
        self.delay = delay
        self.retries = retries

    def search(self, params):
        """Run one search request and return the decoded JSON body."""
        return self.get(API_URL, params)

    def get(self, url, params=None):
        """GET any API URL (absolute, or relative to API_BASE) and decode the JSON."""
        if not url.startswith("https://"):
            url = API_BASE + url
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"
        req = urllib.request.Request(url, headers={
            "Ocp-Apim-Subscription-Key": self.key,
            "Accept": "application/json",
            "User-Agent": "databolaget-fetcher",
        })
        for attempt in range(self.retries + 1):
            time.sleep(self.delay)
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    return json.load(resp)
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise ApiError(f"API refused the key (HTTP {e.code}); is SB_API_KEY current?") from e
                if e.code not in (429, 500, 502, 503, 504) or attempt == self.retries:
                    raise ApiError(f"HTTP {e.code} for {url}") from e
            except urllib.error.URLError as e:
                if attempt == self.retries:
                    raise ApiError(f"Network error for {url}: {e.reason}") from e
            time.sleep(2 ** attempt)


def price_params(lo, hi):
    if lo != int(lo) or hi != int(hi):
        raise ValueError(f"price bounds must be whole kronor, got {lo}-{hi}")
    return {"price.min": int(lo), "price.max": int(hi)}


def count(client, lo, hi, base=None):
    body = client.search({**(base or {}), **price_params(lo, hi), "page": 1, "size": 1})
    try:
        return body["metadata"]["docCount"]
    except (KeyError, TypeError) as e:
        raise ApiError(f"Unexpected response shape: {str(body)[:200]}") from e


def price_slices(client, lo=PRICE_MIN, hi=PRICE_MAX, total=None, log=print, base=None):
    """Yield (lo, hi, docCount) whole-krona ranges that each fit under SLICE_TARGET.

    Bounds are integers and inclusive, and a product priced 15.90 only matches
    a range spanning both 15 and 16. So the halves are [lo, mid] and [mid, hi],
    overlapping on products priced exactly `mid`; fetch_all deduplicates them.
    """
    n = count(client, lo, hi, base) if total is None else total
    if n <= SLICE_TARGET:
        if n:
            yield lo, hi, n
        return
    if hi - lo <= 1:
        raise ApiError(f"{n} products priced {lo}-{hi} kr; can't split further")

    mid = (lo + hi) // 2
    left = count(client, lo, mid, base)
    right = count(client, mid, hi, base)
    exact = count(client, mid, mid, base)
    if left + right - exact != n:
        # Halves that don't add up mean the API isn't applying the price
        # filter the way we think, e.g. renamed or changed parameters.
        raise ApiError(f"Price halves don't add up ({left} + {right} - {exact} != {n}); "
                       "the API's price filter may have changed")
    log(f"  split {lo}-{hi} kr ({n}) -> {left} + {right}")
    yield from price_slices(client, lo, mid, left, log, base)
    yield from price_slices(client, mid, hi, right, log, base)


# No sort order the API offers is stable: products that tie (e.g. same name,
# different vintage) swap places between requests, so paging repeats some and
# skips others. Passes in other orders skip different products, so we run
# them until the slice is complete. Usually the first one or two are enough.
SORT_PASSES = [
    {"sortBy": "Name", "sortDirection": "Ascending"},
    {"sortBy": "Name", "sortDirection": "Descending"},
    {"sortBy": "Price", "sortDirection": "Ascending"},
    {"sortBy": "Price", "sortDirection": "Descending"},
]


def fetch_pages(client, lo, hi, sort=None, pool=None, base=None):
    """Fetch every page of one query. With a thread pool, the first page gives
    totalPages and the rest are fetched concurrently."""
    def get(page):
        body = client.search({**(base or {}), **price_params(lo, hi), **(sort or {}),
                              "page": page, "size": PAGE_SIZE})
        return body.get("products") or [], body.get("metadata") or {}

    products, meta = get(1)
    total_pages = meta.get("totalPages")
    if pool is not None and isinstance(total_pages, int):
        for batch, _ in pool.map(get, range(2, total_pages + 1)):
            products.extend(batch)
        return products

    page = 1
    while True:
        next_page = meta.get("nextPage", -1)
        if not products or next_page in (-1, None) or next_page <= page:
            return products
        page = next_page
        batch, meta = get(page)
        if not batch:
            return products
        products.extend(batch)


def fetch_slice(client, lo, hi, expected, log=print, pool=None, base=None):
    """Fetch every product in a price slice, as a dict keyed by product number."""
    found = {}
    for i, sort in enumerate(SORT_PASSES):
        for p in fetch_pages(client, lo, hi, sort, pool, base):
            if p.get("productNumber"):
                found[p["productNumber"]] = p
        log(f"  {lo}-{hi} kr, pass {i + 1}: {len(found)} of {expected}")
        if len(found) >= expected:
            break
    else:
        # Products can come and go during a run, so leave the verdict to validate().
        log(f"  WARNING: {lo}-{hi} kr still short by {expected - len(found)}")
    return found


def fetch_all(client, log=print, workers=WORKERS, base=None, pool=None):
    """Fetch every product matching `base` (extra search parameters, e.g. a
    store filter). Returns (products, the count the API reported)."""
    total = count(client, PRICE_MIN, PRICE_MAX, base)
    log(f"API reports {total} products")
    by_number = {}
    own_pool = pool is None
    pool = pool or ThreadPoolExecutor(max_workers=workers)
    try:
        for lo, hi, n in price_slices(client, total=total, log=log, base=base):
            by_number.update(fetch_slice(client, lo, hi, n, log, pool, base))
    finally:
        if own_pool:
            pool.shutdown()
    return list(by_number.values()), total


def apk(volume_ml, abv, price):
    """Millilitres of pure alcohol per krona, or None if it can't be computed."""
    try:
        volume_ml, abv, price = float(volume_ml), float(abv), float(price)
    except (TypeError, ValueError):
        return None
    if price <= 0:
        return None
    return round(volume_ml * abv / 100 / price, 4)


def slim(p):
    out = {ours: p.get(theirs) for theirs, ours in FIELDS.items()}
    out["bold"] = (out["bold"] or "").strip()
    out["thin"] = (out["thin"] or "").strip()
    out["grapes"] = out["grapes"] or []
    out["apk"] = apk(out["vol"], out["abv"], out["price"])
    deposit = out["deposit"] or 0
    out["apkDeposit"] = apk(out["vol"], out["abv"], (out["price"] or 0) + deposit)
    return out


def validate(products, api_total, min_products=MIN_PRODUCTS):
    """Return a list of problems; an empty list means the data looks sane."""
    problems = []
    if len(products) < min_products:
        problems.append(f"only {len(products)} products, expected at least {min_products}")
    # Allow a handful of products to change during a ~20 minute run, no more.
    if api_total and len(products) < api_total * 0.999:
        problems.append(f"got {len(products)} of the {api_total} products the API reported")
    missing = sum(1 for p in products if p["price"] is None or p["vol"] is None)
    if missing > len(products) * 0.01:
        problems.append(f"{missing} products lack price or volume")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default="data/products.json")
    ap.add_argument("--min-products", type=int, default=MIN_PRODUCTS)
    ap.add_argument("--workers", type=int, default=WORKERS,
                    help=f"concurrent requests (default {WORKERS}, 1 = sequential)")
    ap.add_argument("--count-only", action="store_true",
                    help="only print how many products the API reports")
    args = ap.parse_args(argv)

    key = os.environ.get("SB_API_KEY")
    if not key:
        sys.exit("SB_API_KEY is not set")
    client = Client(key)

    try:
        if args.count_only:
            print(count(client, PRICE_MIN, PRICE_MAX))
            return
        raw, total = fetch_all(client, workers=max(1, args.workers))
    except ApiError as e:
        sys.exit(f"Fetch failed: {e}")

    products = sorted((slim(p) for p in raw), key=lambda p: p["nr"])
    problems = validate(products, total, args.min_products)
    if problems:
        sys.exit("Refusing to write data:\n  " + "\n  ".join(problems))

    os.makedirs(os.path.dirname(args.out) or ".", exist_ok=True)
    tmp = args.out + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({
            "generatedAt": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "count": len(products),
            "products": products,
        }, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, args.out)
    print(f"Wrote {len(products)} products to {args.out}")


if __name__ == "__main__":
    main()
