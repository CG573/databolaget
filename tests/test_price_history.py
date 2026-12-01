import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import update_price_history as ph  # noqa: E402


def products(**prices):
    return [{"nr": nr, "price": price} for nr, price in prices.items()]


class RecordTest(unittest.TestCase):
    def test_only_changes_are_stored(self):
        h = {"prices": {}}
        ph.record(h, products(a=10.0, b=20.0), "2026-12-01")
        changed = ph.record(h, products(a=10.0, b=18.0), "2026-12-02")
        self.assertEqual(changed, 1)
        self.assertEqual(h["prices"]["a"], [["2026-12-01", 10.0]])
        self.assertEqual(h["prices"]["b"], [["2026-12-01", 20.0], ["2026-12-02", 18.0]])

    def test_second_run_same_day_overwrites(self):
        h = {"prices": {}}
        ph.record(h, products(a=10.0), "2026-12-01")
        ph.record(h, products(a=9.0), "2026-12-02")
        ph.record(h, products(a=8.0), "2026-12-02")
        self.assertEqual(h["prices"]["a"], [["2026-12-01", 10.0], ["2026-12-02", 8.0]])

    def test_missing_products_keep_history(self):
        h = {"prices": {}}
        ph.record(h, products(a=10.0, b=20.0), "2026-12-01")
        ph.record(h, products(a=10.0), "2026-12-02")
        self.assertIn("b", h["prices"])


class DropTest(unittest.TestCase):
    def test_recent_drop_is_marked_and_rise_is_not(self):
        h = {"prices": {}}
        ph.record(h, products(a=10.0, b=10.0), "2026-12-01")
        ph.record(h, products(a=8.0, b=12.0), "2026-12-05")
        items = products(a=8.0, b=12.0)
        self.assertEqual(ph.mark_drops(items, h, "2026-12-06", 30), 1)
        self.assertEqual(items[0]["drop"], {"was": 10.0, "since": "2026-12-05"})
        self.assertNotIn("drop", items[1])

    def test_old_drop_expires(self):
        h = {"prices": {"a": [["2026-01-01", 10.0], ["2026-02-01", 8.0]]}}
        items = products(a=8.0)
        self.assertEqual(ph.mark_drops(items, h, "2026-12-01", 30), 0)

    def test_main_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            prod, hist = os.path.join(d, "p.json"), os.path.join(d, "h.json")
            for day, price in (("2026-12-01", 10.0), ("2026-12-02", 7.5)):
                with open(prod, "w") as f:
                    json.dump({"products": products(a=price)}, f)
                ph.main(["--products", prod, "--history", hist, "--today", day])
            with open(prod) as f:
                self.assertEqual(json.load(f)["products"][0]["drop"],
                                 {"was": 10.0, "since": "2026-12-02"})


if __name__ == "__main__":
    unittest.main()
