import json
import os
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import fetch_stock as fst  # noqa: E402


def product(nr, apk, out=False, pid=True):
    return {"nr": nr, "id": f"id{nr}" if pid else None, "apkDeposit": apk, "outOfStock": out}


class StockClient:
    """Fake stock API: product idN has N in stock, except listed failures."""

    def __init__(self, broken=(), refuse=False):
        self.broken = set(broken)
        self.refuse = refuse
        self.calls = []

    def get(self, url, params=None):
        self.calls.append(url)
        if self.refuse:
            raise fst.ApiError("API refused the key (HTTP 401)")
        _, _, _, store, pid, _ = url.split("/")
        if pid in self.broken:
            raise fst.ApiError("HTTP 500")
        n = int(pid[2:])
        return {"productId": pid, "storeId": store, "stock": n, "isInStoreAssortment": n != 99}


class PickTest(unittest.TestCase):
    products = {p["nr"]: p for p in [
        product("1", 1.0), product("2", 3.0), product("3", 2.0),
        product("4", 9.0, out=True), product("5", 8.0, pid=False),
    ]}

    def test_full_takes_everything_with_an_id(self):
        picked = fst.pick_products(["1", "2", "3", "4", "5", "missing"], self.products)
        self.assertEqual(picked, [("1", "id1"), ("2", "id2"), ("3", "id3"), ("4", "id4")])

    def test_top_takes_best_apk_in_stock(self):
        picked = fst.pick_products(["1", "2", "3", "4", "5"], self.products, top=2)
        self.assertEqual(picked, [("2", "id2"), ("3", "id3")])


class FetchStoreStockTest(unittest.TestCase):
    def test_counts_and_not_in_assortment(self):
        with ThreadPoolExecutor(2) as pool:
            stock = fst.fetch_store_stock(StockClient(), "2501", [("a", "id7"), ("b", "id0"), ("c", "id99")], pool)
        self.assertEqual(stock, {"a": 7, "b": 0, "c": 0})

    def test_a_few_failures_are_left_out(self):
        wanted = [(str(i), f"id{i}") for i in range(1, 41)]
        with ThreadPoolExecutor(2) as pool:
            stock = fst.fetch_store_stock(StockClient(broken={"id5"}), "2501", wanted, pool)
        self.assertEqual(len(stock), 39)
        self.assertNotIn("5", stock)

    def test_many_failures_fail_the_store(self):
        with ThreadPoolExecutor(2) as pool, self.assertRaises(fst.ApiError):
            fst.fetch_store_stock(StockClient(broken={"id1"}), "2501", [("1", "id1"), ("2", "id2")], pool)


class MainTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        d = self.dir.name
        products = [product(str(i), float(i)) for i in range(1, 11)]
        with open(os.path.join(d, "products.json"), "w") as f:
            json.dump({"products": products}, f)
        stores = os.path.join(d, "stores")
        os.makedirs(stores)
        with open(os.path.join(stores, "index.json"), "w") as f:
            json.dump([{"id": "2501", "count": 10}, {"id": "0102", "count": 10},
                       {"id": "9999", "count": None}], f)
        for s in ("2501", "0102"):
            with open(os.path.join(stores, f"{s}.json"), "w") as f:
                json.dump({"products": [str(i) for i in range(1, 11)]}, f)

    def tearDown(self):
        self.dir.cleanup()

    def run_main(self, client, *args):
        d = self.dir.name
        with mock.patch.object(fst, "Client", return_value=client), \
                mock.patch.dict(os.environ, {"SB_API_KEY": "test"}):
            fst.main(["--products", os.path.join(d, "products.json"),
                      "--stores-dir", os.path.join(d, "stores"),
                      "--out-dir", os.path.join(d, "out"), "--workers", "2", *args])

    def read(self, store):
        with open(os.path.join(self.dir.name, "out", f"{store}.stock.json")) as f:
            return json.load(f)

    def test_full_and_top_stores(self):
        client = StockClient()
        self.run_main(client, "--full", "2501", "--top", "3")
        full, top = self.read("2501"), self.read("0102")
        self.assertTrue(full["full"])
        self.assertEqual(len(full["stock"]), 10)
        self.assertFalse(top["full"])
        self.assertEqual(top["stock"], {"10": 10, "9": 9, "8": 8})
        self.assertFalse(os.path.exists(os.path.join(self.dir.name, "out", "9999.stock.json")))
        self.assertEqual(len(client.calls), 13)

    def test_full_stores_then_oldest_counts_first(self):
        stores = os.path.join(self.dir.name, "stores")
        ids = ["0102", "0103", "0104", "2501"]
        with open(os.path.join(stores, "index.json"), "w") as f:
            json.dump([{"id": s, "count": 1} for s in ids], f)
        for s in ids:
            with open(os.path.join(stores, f"{s}.json"), "w") as f:
                json.dump({"products": ["1"]}, f)
        for s, day in (("0102", 28), ("0103", 12), ("2501", 29)):  # 0104 has no counts yet
            with open(os.path.join(stores, f"{s}.stock.json"), "w") as f:
                json.dump({"fetchedAt": f"2026-12-{day}T03:00:00+00:00"}, f)
        client = StockClient()
        self.run_main(client, "--full", "2501", "--top", "1", "--workers", "1")
        self.assertEqual([url.split("/")[3] for url in client.calls], ["2501", "0104", "0103", "0102"])

    def test_refused_key_stops_the_run(self):
        with self.assertRaises(SystemExit):
            self.run_main(StockClient(refuse=True), "--full", "2501")


if __name__ == "__main__":
    unittest.main()
