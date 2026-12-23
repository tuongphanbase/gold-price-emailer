"""Run: python -m unittest discover tests

With BIG_CHANGES_ONLY the bot emails only when a price moved at least
BIG_CHANGE_PCT % since the prices in its last email.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import gold_price_emailer as bot  # noqa: E402

SNAP = {"gold": {"table_0": {"SJC 1L": 150_000_000, "Nhẫn 9999": 140_000_000}},
        "silver": {"Phú Quý - Bạc 999": 2_000_000}}


class BigChanges(unittest.TestCase):
    def test_moves_at_or_over_the_threshold(self):
        ref = bot.flat_prices(SNAP)
        now = dict(ref)
        now["table_0 | SJC 1L"] = 154_500_000      # +3.0%
        now["table_0 | Nhẫn 9999"] = 141_000_000   # +0.7%
        now["silver | Phú Quý - Bạc 999"] = 1_900_000  # -5%
        moves = bot.moves_since(ref, now, 3)
        self.assertEqual([m[0] for m in moves], ["Phú Quý - Bạc 999", "SJC 1L"])
        self.assertAlmostEqual(moves[0][3], -5.0)

    def test_small_moves_and_new_items_are_quiet(self):
        ref = bot.flat_prices(SNAP)
        now = {**ref, "table_0 | SJC 1L": 151_000_000, "table_0 | Mới": 1}
        self.assertEqual(bot.moves_since(ref, now, 3), [])

    def test_hash_save_keeps_sent_prices(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "state", "last_price.json")
            bot.save_last_hash("a", path, sent_prices={"x": 1})
            bot.save_last_hash("b", path)
            with open(path) as f:
                state = json.load(f)
            self.assertEqual(bot.load_last_hash(path), "b")
        self.assertEqual((state["hash"], state["sent_prices"]), ("b", {"x": 1}))


if __name__ == "__main__":
    unittest.main()
