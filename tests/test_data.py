"""Run: python -m unittest discover tests

Offline checks on parsing and on the figures built from it, using small
hand-written HTML and history samples (no network).
"""
import importlib.util
import json
import os
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "gold_price_emailer.py")

_spec = importlib.util.spec_from_file_location("emailer_data_under_test", SCRIPT)
gpe = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(gpe)

SILVER_HTML = """
<table>
  <tr><th>Thương hiệu</th><th>Mua vào</th><th>Bán ra</th><th>Biến động 24h</th></tr>
  <tr><td>Phú Quý <a href="#"><span class="material-symbols-outlined">open_in_new</span></a>
      BẠC MIẾNG PHÚ QUÝ 999 1 LƯỢNG</td>
      <td>1.556.000</td><td>1.604.000</td><td>+4.000 <span>trending_up</span></td></tr>
  <tr><td>DOJI <i>open_in_new</i> BẠC DOJI 99.9 - 1 LƯỢNG</td>
      <td>1.630.000</td><td>1.679.000</td><td>0</td></tr>
</table>
"""

# Shape of giavang.org's summary table: region cell with rowspan, prices
# in nghìn đồng/lượng.
SUMMARY = [[
    {"region": "Hà Nội", "label": "SJC", "buy": "133.500", "sell": "135.500"},
    {"region": "Hà Nội", "label": "Ngọc Thẩm", "buy": "133.000", "sell": "135.000"},
]]


class SilverLabels(unittest.TestCase):
    def test_icon_text_is_not_part_of_the_product_name(self):
        rows = gpe.parse_silver_table(SILVER_HTML)
        self.assertEqual(
            [(r["brand"], r["product"]) for r in rows],
            [("Phú Quý", "BẠC MIẾNG PHÚ QUÝ 999 1 LƯỢNG"), ("DOJI", "BẠC DOJI 99.9 - 1 LƯỢNG")],
        )
        self.assertEqual(rows[0]["sell"], "1.604.000")
        self.assertEqual(rows[0]["change_24h"], "+4.000")

    def test_old_history_labels_are_renamed(self):
        old = {"2026-12-20": {"gold": {}, "silver": {
            "Phú Quý - open_in_new BẠC MIẾNG PHÚ QUÝ 999 1 LƯỢNG": 1604000}}}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(old, f, ensure_ascii=False)
            history = gpe.load_history(path)
        self.assertEqual(history["2026-12-20"]["silver"],
                         {"Phú Quý - BẠC MIẾNG PHÚ QUÝ 999 1 LƯỢNG": 1604000})


class History(unittest.TestCase):
    def test_failed_run_keeps_earlier_figures_for_the_same_day(self):
        earlier = {"gold": {"table_0": {"SJC": 135500}}, "silver": {"X - Y": 1604000}}
        failed = {"gold": {}, "silver": {}}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.json")
            saved = gpe.save_history({"2026-12-21": earlier}, "2026-12-21", failed, path)
        self.assertEqual(saved["2026-12-21"], earlier)

    def test_new_figures_still_replace_earlier_ones(self):
        earlier = {"gold": {"table_0": {"SJC": 135500}}, "silver": {"X - Y": 1604000}}
        newer = {"gold": {"table_0": {"SJC": 136000}}, "silver": {}}
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "h.json")
            saved = gpe.save_history({"2026-12-21": earlier}, "2026-12-21", newer, path)
        self.assertEqual(saved["2026-12-21"]["gold"], {"table_0": {"SJC": 136000}})
        self.assertEqual(saved["2026-12-21"]["silver"], {"X - Y": 1604000})


class GoldUnits(unittest.TestCase):
    def test_gold_to_dong(self):
        self.assertEqual(gpe._gold_to_dong(135500), 135_500_000)
        self.assertEqual(gpe._gold_to_dong(135_500_000), 135_500_000)
        self.assertIsNone(gpe._gold_to_dong(None))

    def test_domestic_world_gap_is_in_dong(self):
        world = {"data": {"vnd_per_luong": 130_000_000}}
        gap = {r["label"]: r["gap"] for r in gpe.compute_domestic_world_gap(SUMMARY, world)}
        self.assertEqual(gap, {"SJC": 5_500_000, "Ngọc Thẩm": 5_000_000})

    def test_portfolio_value_uses_the_same_unit_as_buy_price(self):
        silver_rows = gpe.parse_silver_table(SILVER_HTML)
        holdings = [
            {"label": "SJC", "kind": "gold", "amount": 2, "buy_price": 140000000},
            {"label": "Phú Quý - BẠC MIẾNG PHÚ QUÝ 999 1 LƯỢNG", "kind": "silver", "amount": 10, "buy_price": 2000000},
        ]
        p = gpe.compute_holdings(holdings, SUMMARY, silver_rows)
        gold, silver = p["items"]
        self.assertTrue(gold["matched"])
        self.assertEqual(gold["value"], 271_000_000)
        self.assertEqual(gold["gain"], -9_000_000)
        self.assertTrue(silver["matched"])  # README's label format now matches
        self.assertEqual(silver["value"], 16_040_000)

    def test_seller_spread_note_is_in_dong(self):
        note = gpe._price_spread_note(SUMMARY[0])
        self.assertIn("500.000 đ", note)


class SourceHealth(unittest.TestCase):
    def test_empty_summary_table_is_reported(self):
        ok = {"data": {}}
        health = gpe.compute_source_health({}, {"rows": []}, {}, ok, ok, summary_tables=[])
        self.assertIn("Vàng - tổng hợp", health["failures"])
        health = gpe.compute_source_health({}, {"rows": []}, {}, ok, ok, summary_tables=SUMMARY)
        self.assertEqual(health["failures"], [])


if __name__ == "__main__":
    unittest.main()
