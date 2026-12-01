import os
import random
import sys
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fetch_products as fp  # noqa: E402


class FakeClient:
    """Mimics the search API over an in-memory product list, including the cap."""

    def __init__(self, products, cap=fp.RESULT_CAP, honour_price=True):
        self.products = products
        self.cap = cap
        self.honour_price = honour_price
        self.calls = 0
        self.lock = threading.Lock()

    def search(self, params):
        with self.lock:
            self.calls += 1
        hits = self.products
        if self.honour_price:
            # Like the real API: whole-krona inclusive bounds, and a bound
            # that isn't an int-looking value is silently ignored.
            def bound(v, default):
                return int(v) if isinstance(v, int) or str(v).isdigit() else default
            lo = bound(params["price.min"], float("-inf"))
            hi = bound(params["price.max"], float("inf"))
            hits = [p for p in hits if lo <= p["price"] <= hi]
        if params.get("sortBy") == "Price":
            hits = sorted(hits, key=lambda p: (p["price"], p["productNumber"]))
        else:  # treat the product number as the name
            hits = sorted(hits, key=lambda p: p["productNumber"])
        if params.get("sortDirection") == "Descending":
            hits = hits[::-1]
        size, page = params["size"], params["page"]
        visible = hits[: self.cap]
        start = (page - 1) * size
        batch = visible[start:start + size]
        more = start + size < len(visible)
        total_pages = -(-len(visible) // size)
        return {"metadata": {"docCount": len(hits), "nextPage": page + 1 if more else -1,
                             "totalPages": total_pages},
                "products": batch}


class UnstableClient(FakeClient):
    """Like the real API: some pages swap their first product for the previous
    page's last, so a single pass repeats some products and misses others.
    Which pages do it varies per request, like ties reordering in the real
    API, but is seeded so the tests are repeatable."""

    def __init__(self, *args, swap_rate=0.5, seed=1, **kwargs):
        super().__init__(*args, **kwargs)
        self.swap_rate = swap_rate
        self.rng = random.Random(seed)

    def search(self, params):
        body = super().search(params)
        page = params["page"]
        with self.lock:
            swap = self.rng.random() < self.swap_rate
        if swap and page > 1 and body["products"]:
            prev = super().search({**params, "page": page - 1})["products"]
            with self.lock:
                self.calls -= 1
            body["products"] = [prev[-1]] + body["products"][1:]
        return body


def make_products(n):
    # Spread prices out and repeat some, including whole prices on split points
    # and prices between whole kronor (x.90).
    return [{"productNumber": str(i), "price": 10 + (i * 7) % 5000 + (0.9 if i % 3 else 0),
             "volume": 330, "alcoholPercentage": 5.0} for i in range(n)]


def quiet(*_):
    pass


class FetchAllTest(unittest.TestCase):
    def setUp(self):
        self._slice, self._cap = fp.SLICE_TARGET, fp.RESULT_CAP
        fp.SLICE_TARGET, fp.RESULT_CAP = 900, 1000

    def tearDown(self):
        fp.SLICE_TARGET, fp.RESULT_CAP = self._slice, self._cap

    def test_gets_every_product_past_the_cap(self):
        products = make_products(3500)
        got, total = fp.fetch_all(FakeClient(products, cap=1000), log=quiet)
        self.assertEqual(total, 3500)
        self.assertEqual({p["productNumber"] for p in got}, {p["productNumber"] for p in products})

    def test_single_query_would_truncate(self):
        # Guards the premise: without slicing the fake API really does cut off.
        got = fp.fetch_pages(FakeClient(make_products(3500), cap=1000), 0, 1_000_000)
        self.assertEqual(len(got), 1000)

    def test_unstable_paging_is_completed_by_second_pass(self):
        products = make_products(500)
        client = UnstableClient(products)
        one_pass = {p["productNumber"] for p in fp.fetch_pages(client, 0, 100_000)}
        self.assertLess(len(one_pass), 500)  # premise: one pass misses products
        got = fp.fetch_slice(client, 0, 100_000, 500, log=quiet)
        self.assertEqual(set(got), {p["productNumber"] for p in products})

    def test_concurrent_matches_sequential(self):
        products = make_products(3500)
        seq, _ = fp.fetch_all(UnstableClient(products, cap=1000), log=quiet, workers=1)
        con, _ = fp.fetch_all(UnstableClient(products, cap=1000), log=quiet, workers=4)
        want = {p["productNumber"] for p in products}
        self.assertEqual({p["productNumber"] for p in seq}, want)
        self.assertEqual({p["productNumber"] for p in con}, want)

    def test_concurrent_pages_keep_every_product(self):
        products = make_products(300)
        with ThreadPoolExecutor(4) as pool:
            got = fp.fetch_pages(FakeClient(products), 0, 100_000, pool=pool)
        self.assertEqual(sorted(p["productNumber"] for p in got),
                         sorted(p["productNumber"] for p in products))

    def test_stable_slice_needs_only_one_pass(self):
        client = FakeClient(make_products(300))
        fp.fetch_slice(client, 0, 100_000, 300, log=quiet)
        self.assertEqual(client.calls, 10)  # 300 / 30 pages, no second pass

    def test_ignored_price_filter_is_detected(self):
        with self.assertRaises(fp.ApiError):
            fp.fetch_all(FakeClient(make_products(3500), cap=1000, honour_price=False), log=quiet)

    def test_decimal_bounds_are_rejected(self):
        with self.assertRaises(ValueError):
            fp.price_params(10.5, 20)

    def test_too_many_at_one_price_is_detected(self):
        products = [{"productNumber": str(i), "price": 99.0} for i in range(2000)]
        with self.assertRaises(fp.ApiError):
            fp.fetch_all(FakeClient(products, cap=1000), log=quiet)


class SlimAndValidateTest(unittest.TestCase):
    def test_apk(self):
        self.assertAlmostEqual(fp.apk(750, 14.5, 139), 0.7824, places=4)
        self.assertIsNone(fp.apk(750, 14.5, 0))
        self.assertIsNone(fp.apk(None, 5, 10))
        self.assertEqual(fp.apk(330, 0, 10), 0)

    def test_slim_strips_names_and_adds_deposit_apk(self):
        p = fp.slim({"productNumber": "1", "productNameBold": " Brand ", "productNameThin": None,
                     "volume": 330, "alcoholPercentage": 5.3, "price": 9.0, "recycleFee": 1.0})
        self.assertEqual((p["bold"], p["thin"], p["grapes"]), ("Brand", "", []))
        self.assertGreater(p["apk"], p["apkDeposit"])

    def test_validate(self):
        good = [fp.slim({"productNumber": str(i), "price": 10, "volume": 330,
                         "alcoholPercentage": 5}) for i in range(100)]
        self.assertEqual(fp.validate(good, 100, min_products=50), [])
        self.assertTrue(fp.validate(good, 100, min_products=500))
        self.assertTrue(fp.validate(good, 200, min_products=50))


if __name__ == "__main__":
    unittest.main()
