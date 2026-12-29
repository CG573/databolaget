# Databolaget

Find the most alcohol per krona at Systembolaget. I don't trust
alkolist.github.io, so I made my own.

**https://cg573.github.io/databolaget/**

The site lists Systembolaget's whole assortment (about 28,000 products) and
sorts it by **APK**: millilitres of pure alcohol per krona.
Pick a store to see only what it carries, or up to four to compare: each gets a
column with its stock, and you can show only what they share, where they differ,
or what just one of them has.

```
APK = volume (ml) × alcohol (%) / 100 / price (kr)
```

By default the price includes the deposit (pant), since that's what you pay at
the till. Untick "Pris inkl. pant" to compare without it.

## How it works

```
GitHub Actions (nightly, 03:00 UTC)
  ├─ test: python -m unittest
  ├─ build: scripts/fetch_products.py  →  _site/data/products.json
  │         + index.html, script.js, style.css
  └─ deploy: GitHub Pages
```

- **`scripts/fetch_products.py`** fetches every product from the API behind
  systembolaget.se and writes a slim JSON file (about 7 MB, 1 MB gzipped). It
  only uses the Python standard library.
- **`index.html`, `script.js`, `style.css`** make up a static page with no build step
  and no framework. It loads the JSON once and filters and sorts in the browser.
- The data is never committed. Each run deploys a fresh copy, and if a fetch
  fails nothing is deployed, so the site keeps the last good data.
- A push that only changes the page skips the fetch and redeploys the live data
  (after checking it's complete), so page changes go out in about a minute.
- Price history is kept on the `data` branch (`price_history.json`, changes
  only). Products that got cheaper in the last 30 days get a "Sänkt pris" badge.
- **`scripts/fetch_stores.py`** records which products each store carries
  (`stores/<id>.json` on the `data` branch, plus `stores/index.json` for the
  picker). The stores in `NIGHTLY_STORES` in the workflow (Luleå's three) are
  fetched every night. All 455 stores would take about 5.5 hours, so each night
  also fetches the seventh of them with the oldest lists, and every store is
  refreshed about once a week.
- **`scripts/fetch_stock.py`** records how many of each product a store has
  (`stores/<id>.stock.json`). The stock API takes one product per request, so
  it fetches every product in the `NIGHTLY_STORES` and the top 100 by APK in
  every other store, about 52,000 requests. It runs in the background of the
  nightly job while the products and store lists are fetched, and uses the
  previous night's data to pick products. It stops after 240 minutes; stores
  it didn't reach go first the next night. The counts are from the night, not
  live; the API only allows browser calls from systembolaget.se itself.

### API quirks the fetcher works around

The search API (`api-extern.systembolaget.se/sb-api-ecommerce/v2/productsearch/search`)
isn't public or documented. These quirks were found by testing:

- **Results are capped at 9,990 per query** (333 pages of 30). The fetcher splits
  the price range in half until every slice is under 9,000 products.
- **Pages always hold 30 products**, whatever `size` you ask for.
- **Price filters only take whole kronor.** A decimal bound, even `10.0`, is
  silently ignored. Bounds are inclusive, so slices overlap on their edges and
  are deduplicated.
- **No sort order is stable.** Products that tie swap places between requests, so
  one pass through a slice repeats some products and skips others. The fetcher
  re-reads short slices in other orders (name ascending/descending, then price)
  until it has them all.
- **The key** is the `Ocp-Apim-Subscription-Key` that systembolaget.se itself
  sends. It can change without warning; a run failing with HTTP 401 means it
  has. Copy the new one from your browser's DevTools (Network tab, any
  `api-extern` request) into the repository secret `SB_API_KEY`.

The fetcher refuses to write anything if the counts don't add up, or if it ends
up with less than 99.9% of the products the API reports.

## Running it locally

```sh
# Fetch the data (about 12 minutes)
SB_API_KEY=... python scripts/fetch_products.py

# Fetch some stores' product lists (about a minute per store)
SB_API_KEY=... python scripts/fetch_stores.py --stores 2501,2503,2520

# Fetch stock counts for those stores (needs both of the above)
SB_API_KEY=... python scripts/fetch_stock.py --products data/products.json \
    --stores-dir data/stores --full 2501,2503,2520 --top 0 --out-dir data/stores

# Just check that the key works
SB_API_KEY=... python scripts/fetch_products.py --count-only

# Serve the page
python -m http.server 8000
```

Then open http://localhost:8000.

## Tests

```sh
python -m unittest discover -s tests
```

The tests run the fetcher against a fake API that copies the real one's quirks:
the result cap, whole-krona price bounds and unstable paging.

## Plans

See [TODO.md](TODO.md).
