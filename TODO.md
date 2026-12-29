# TODO

## 1. Fetcher (done 2026-12-01)

- [x] Write `scripts/fetch_products.py`: plain stdlib Python calling the search
      API directly, with no CLI dependency.
- [x] Split the price range in half until each slice is under the 9,990 result
      cap, page through each slice and deduplicate by `productNumber`.
- [x] Fail loudly when the price filter stops working, when one price has too
      many products to split, or when fewer than 20k products come back.
- [x] Slim output (`data/products.json`) with `generatedAt`, trimmed names,
      `apk` and `apkDeposit`.
- [x] Unit tests with a fake API that enforces the cap (`python -m unittest discover -s tests`).
- [x] **Get a working API key** and run `SB_API_KEY=... python scripts/fetch_products.py --count-only` (27,830).
- [x] Confirm the API assumptions against a real response and fix the script where they're wrong:
  - [x] endpoint `api-extern.systembolaget.se/sb-api-ecommerce/v2/productsearch/search`
        (seen from the site on 2026-12-01; it was v1 when the old CLI was written)
  - [x] `price.min` / `price.max` filter parameter names, `page` and `size=30`
  - [x] `metadata.docCount`, `nextPage` and `totalPages` in the response
  - [x] page size: the API silently caps every page at 30 (31 to 1000 all return 30)
  - [x] price bounds must be whole kronor and are inclusive; a decimal bound is silently ignored
  - [x] no stable sort: products with tied sort values swap between pages, so
        one pass repeats some and skips others. Fixed with a second pass in the
        opposite order (name ascending + descending, then price if still short).
  - [x] result cap: 333 pages of 30 = 9,990 per query (exactly the old file's count);
        slices stay under 9,000
- [x] Speed up the run: pages within a pass are fetched concurrently
      (`--workers`, default 4). 3.3x faster on a real 669-product slice, same products.
- [x] Time a full run with 4 workers: 712 s (about 12 min). Big slices need 2-3 passes.
- [x] Do a full run: 27,830 of 27,830 unique products, 7.2 MB, 712 s with 4 workers (2026-12-01).
- [x] Spot-check 10 products against their pages on the website: price, price with
      deposit, volume, ABV and deposit all match on 10 of 10.
- [x] Product links: the API has no URL, but `https://www.systembolaget.se/<productNumber>`
      redirects to the product page (and 404s for unknown numbers). The page builds it.
- [x] Keep out-of-stock and order-only (`BS`) products in the file (it's only
      7.2 MB) and filter them in the UI.

## 2. Workflow and deploy

- [x] Store the key as the repository secret `SB_API_KEY`. It's Systembolaget's
      own site key and may change; a 401 in the run means copy the new one from DevTools.
- [x] In the repo settings, set Pages > Source to "GitHub Actions".
- [x] Rewrite `.github/workflows/update-products.yml`: run the tests, run the
      fetcher, build the site and deploy with `actions/upload-pages-artifact` +
      `actions/deploy-pages` instead of committing data. Runs nightly, on push
      to master and by hand.
- [x] Add `permissions: pages: write, id-token: write` (deploy job only).
- [x] A failed fetch fails the job and nothing is deployed, so the live site keeps yesterday's data.
- [x] Run tests on pull requests (tests only, no fetch or deploy).
- [x] Don't push the workflow before step 3's data loading (the page now reads `data/products.json`).
- [x] Pushes that only change the page reuse the live data (checked by
      `scripts/check_products.py`) and deploy in about a minute; nightly runs and
      pushes touching `scripts/` or `.github/` refetch.
- [x] Choose one host: GitHub only. The LTU GitLab remote was dropped on 2026-12-01.

## 3. Frontend (done 2026-12-01)

Out-of-stock products are hidden by default; order items are shown with a badge.

- [x] Load `data/products.json` (new shape: `{generatedAt, count, products}`) and remove the GitHub API call for "Senast uppdaterad".
- [x] Remove the duplicate `fetchData()` call.
- [x] Render only the top ~200 rows, with a "visa fler" (show more) button, or use a virtualized list.
- [x] Precompute a lowercase search string for each product at load time.
- [x] Filters: category, max price, max volume, minimum ABV, "dölj ordervaror" (hide order items), "dölj slutsålda" (hide out of stock).
- [x] Fix "Inga ordervaror" to mean `assortment !== 'BS'`.
- [x] Toggle for APK with or without deposit (pant).
      On by default, since the site's shelf price includes the deposit (`priceInclVat`).
- [x] Show APK 0 as `0.00`, not `-`.
- [x] Clickable column headers for sorting.
- [x] Keep filter and sort state in the URL query string.
- [x] "Dölj USA" and "Bara EU" filters, same EU list as Systembolaget: Xpanded
      ("EU" counts as EU; "Okänt ursprung" and similar don't). Country shown next to category.

## 4. Polish

- [x] Restyle as a mix of systembolaget.se and Datasektionen at LTU: their colours and
      layout, free look-alike fonts, no logos or copied assets, and a footer saying it's
      not affiliated with either.

- [x] Card layout for phones (under 700 px), with the column headers as sort buttons.
- [x] Price history (`price_history.json` on the `data` branch, changes only) and a
      "Sänkt pris" badge for drops in the last 30 days, plus a "Bara sänkta priser" filter.
- [ ] Check the first nightly run creates the `data` branch, and that drops appear after a price change.
- [x] Rewrite `README.md`; the GitLab Pages template is still there.

## 5. Store availability (done 2026-12-01)

- [x] Find how the site filters by store: the same search API with
      `storeId=<id>&isInStoreAssortmentSearch=true`; `v1/site/stores` lists all 455 stores.
- [x] `scripts/fetch_stores.py`: per-store product lists on the `data` branch, Luleå's
      three nightly plus a rotating seventh of all stores (every store weekly).
- [x] "Butik" picker on the page, Luleå's stores first, saved in the URL as `butik`.
      Checked against systembolaget.se: Storgatan 61 + Öl = 353 on both.
- [x] Compare up to four stores ("Jämför med", saved in the URL as `jamfor` and `visa`):
      a stock column per store, and buttons for what they share, where they differ and
      what only one has. Products without a fetched count show "Finns" and count as in stock.
- [ ] Check after a week that every store has a list (the picker shows "inga data än" until then).
- [x] Stock counts: the site gets "N st i butiken" from
      `v1/stockbalance/store/<storeId>/<productId>/`, one product per request and only
      callable from systembolaget.se in a browser (CORS), so it's fetched nightly instead:
      every product in Luleå's three stores, each other store's top 100 by APK
      (`scripts/fetch_stock.py`, about 52,000 requests, in the background of the nightly run).
- [ ] Check after the first nightly run how long the stock fetch takes, and that
      the counts match systembolaget.se.

## Future: sister project "Systembolaget: Xpanded" (Firefox extension)

Start once Databolaget is working well. A separate repo, a WebExtension for
systembolaget.se, with every feature toggleable from the extension popup.

- [ ] Toggle: hide all products from the US.
- [ ] Toggle: hide anything not from an EU country.
- [ ] Toggle: replace "kr/l" with APK on product cards and product pages.
- [ ] Sort and filter by APK natively on the site's own search pages.
- [ ] Maybe: show "N st i butiken" right in search results. The stock endpoint
      (`v1/stockbalance/store/<storeId>/<productId>/`) allows calls from systembolaget.se,
      so the extension can use it live, unlike Databolaget.
- [ ] Open questions:
  - [ ] Hide products in the DOM, or rewrite the site's
        `productsearch/search` responses? Rewriting gives correct pages and
        counts, and is probably the only way to get native APK sorting.
  - [ ] The site loads pages dynamically, so watch for changes
        (`MutationObserver`) instead of running once on page load.
  - [ ] Keep the EU country list in one place, matching the Swedish names in
        the `country` field ("Spanien", "Frankrike", ...).
  - [ ] Share the APK formula (with/without deposit) with Databolaget.

## Cleanup (done 2026-12-01)

- [x] Delete `scripts/systembolaget_apk_wrapper.py`, `scripts/fetch_products_with_apk.py`
      and the old `data/products_with_apk.json`.
- [x] Remove `scripts/__pycache__/` from git and add a `.gitignore`.
- [x] Remove the empty `requirements.txt`, or fill it in if dependencies appear.
