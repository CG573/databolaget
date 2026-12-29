import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fetch_stores as fs  # noqa: E402
from test_fetch_products import UnstableClient, make_products  # noqa: E402

STORES = [
    {"siteId": "2501", "alias": None, "address": "Storgatan 61", "city": "LULEÅ", "county": "Norrbottens län"},
    {"siteId": "0102", "alias": "Fältöversten", "address": "Karlaplan 13", "city": "STOCKHOLM", "county": "Stockholms län"},
    {"siteId": "9999", "alias": None, "address": "Gatan 1", "city": "UPPLANDS VÄSBY", "county": "Stockholms län"},
]


class StoreClient(UnstableClient):
    """Fake API where each store carries every n-th product, with the real
    API's unstable paging, plus the store list endpoint."""

    def __init__(self, products, broken=(), **kwargs):
        super().__init__(products, **kwargs)
        self.all_products = products
        self.broken = set(broken)

    def get(self, url, params=None):
        assert url == fs.STORES_URL
        return STORES

    def search(self, params):
        store = params.get("storeId")
        if store in self.broken:
            raise fs.ApiError("HTTP 500")
        step = {"2501": 2, "0102": 3, "9999": 5}[store]
        self.products = self.all_products[::step]
        return super().search(params)


class FetchStoreTest(unittest.TestCase):
    def test_store_list_is_complete_despite_unstable_paging(self):
        products = make_products(600)
        client = StoreClient(products)
        with ThreadPoolExecutor(2) as pool:
            numbers, total = fs.fetch_store(client, "2501", pool)
        self.assertEqual(total, 300)
        self.assertEqual(numbers, sorted(p["productNumber"] for p in products[::2]))

    def test_tidy_city(self):
        self.assertEqual(fs.tidy_city("UPPLANDS VÄSBY"), "Upplands Väsby")
        self.assertEqual(fs.tidy_city("LULEÅ"), "Luleå")
        self.assertEqual(fs.tidy_city(None), "")


class RotationTest(unittest.TestCase):
    def save(self, out_dir, ids, day):
        for s in ids:
            fs.write_json(os.path.join(out_dir, f"{s}.json"),
                          {"id": s, "fetchedAt": f"2026-12-{day:02d}T03:00:00+00:00", "products": []})

    def test_seven_runs_cover_every_store_once(self):
        ids = [f"{i:04d}" for i in range(455)]
        with tempfile.TemporaryDirectory() as d:
            fetched = []
            for day in range(1, 8):
                picked = fs.oldest(ids, 7, d)
                self.assertEqual(len(picked), 65)
                self.save(d, picked, day)
                fetched += picked
        self.assertEqual(sorted(fetched), ids)

    def test_never_fetched_then_oldest_first(self):
        with tempfile.TemporaryDirectory() as d:
            self.save(d, ["a"], 12)
            self.save(d, ["b"], 28)
            self.save(d, ["c"], 11)
            self.assertEqual(fs.oldest(["a", "b", "c", "d"], 2, d), ["d", "c"])

    def test_no_rotation(self):
        self.assertEqual(fs.oldest(["a"], 0, "unused"), [])


class MainTest(unittest.TestCase):
    def run_main(self, out_dir, client, *args):
        with mock.patch.object(fs, "Client", return_value=client), \
                mock.patch.dict(os.environ, {"SB_API_KEY": "test"}):
            fs.main(["--out-dir", out_dir, "--workers", "2", *args])
        with open(os.path.join(out_dir, "index.json")) as f:
            return {e["id"]: e for e in json.load(f)}

    def test_partial_run_keeps_other_stores_and_featured_come_first(self):
        products = make_products(300)
        with tempfile.TemporaryDirectory() as d:
            self.run_main(d, StoreClient(products), "--stores", "all")
            index = self.run_main(d, StoreClient(products), "--stores", "2501", "--featured", "2501")
            self.assertEqual(index["2501"]["count"], 150)
            self.assertEqual(index["0102"]["count"], 100)  # kept from the first run
            self.assertTrue(index["2501"]["featured"])
            self.assertEqual(index["9999"]["city"], "Upplands Väsby")
            with open(os.path.join(d, "index.json")) as f:
                self.assertEqual(json.load(f)[0]["id"], "2501")

    def test_failed_store_keeps_previous_list(self):
        products = make_products(300)
        with tempfile.TemporaryDirectory() as d:
            self.run_main(d, StoreClient(products), "--stores", "all")
            with open(os.path.join(d, "0102.json")) as f:
                before = json.load(f)
            # One of three stores failing is over the 10% limit, so the run
            # fails, but only after writing the others and the index.
            with self.assertRaises(SystemExit):
                self.run_main(d, StoreClient(products, broken={"0102"}), "--stores", "all")
            with open(os.path.join(d, "0102.json")) as f:
                self.assertEqual(json.load(f), before)

    def test_rotate_adds_the_oldest_of_the_other_stores(self):
        products = make_products(300)
        with tempfile.TemporaryDirectory() as d:
            for s, day in (("2501", 10), ("0102", 20), ("9999", 15)):
                fs.write_json(os.path.join(d, f"{s}.json"), {
                    "id": s, "fetchedAt": f"2026-12-{day}T03:00:00+00:00", "products": []})
            index = self.run_main(d, StoreClient(products), "--stores", "2501", "--rotate", "2")
        self.assertEqual({s: e["count"] for s, e in index.items()}, {"2501": 150, "9999": 60, "0102": 0})

    def test_unknown_store_is_rejected(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(SystemExit):
            self.run_main(d, StoreClient(make_products(30)), "--stores", "1234")


if __name__ == "__main__":
    unittest.main()
