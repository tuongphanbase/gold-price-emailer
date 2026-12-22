"""The price-history chart: which items it shows and how it reaches the email."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import gold_price_emailer as bot  # noqa: E402

HISTORY = {
    "2026-12-19": {"gold": {"table_0": {"SJC": 136000, "PNJ": 136000}, "table_1": {"SJC": 135000}},
                   "silver": {"Phú Quý - BẠC THỎI 1KILO": 43000000}},
    "2026-12-20": {"gold": {}, "silver": {}},  # a run where the sources failed
    "2026-12-21": {"gold": {"table_0": {"SJC": 135500, "PNJ": 135400}, "table_1": {"SJC": 135300}},
                   "silver": {"Phú Quý - BẠC THỎI 1KILO": 42000000}},
}


class ChartPanelsTest(unittest.TestCase):
    def test_usual_items_in_dong(self):
        panels = bot.build_chart_panels(HISTORY, "2026-12-21")
        self.assertEqual([p["title"] for p in panels],
                         ["Vàng miếng SJC (lượng)", "Nhẫn trơn SJC (lượng)", "BẠC THỎI 1KILO"])
        self.assertEqual(panels[2]["detail"], "Phú Quý")
        self.assertEqual(panels[0]["last"], 135_500_000)  # stored in nghìn đồng
        self.assertEqual(len(panels[0]["points"]), 2)  # the failed day is skipped, not drawn as zero

    def test_watched_items_come_first(self):
        panels = bot.build_chart_panels(HISTORY, "2026-12-21", ["PNJ", "Không có"])
        self.assertEqual(panels[0]["title"], "PNJ (miếng)")
        self.assertEqual(len(panels), 4)

    def test_first_day_has_no_chart(self):
        self.assertEqual(bot.build_chart_panels({"2026-12-21": HISTORY["2026-12-21"]}, "2026-12-21"), [])

    def test_one_number_style(self):
        self.assertEqual([bot._shop_number(t) for t in ("1,537,000", "1.537.000", "131.500", "_", "", None)],
                         ["1.537.000", "1.537.000", "131.500", "_", "", None])

    def test_chart_is_above_the_long_tables(self):
        # Gmail cuts an email off after about 100 KB.
        with open(bot.__file__, encoding="utf-8") as f:
            source = f.read()
        self.assertLess(source.index("COLOR_TEXT, chart_html)"), source.index("COLOR_GOLD, summary_html)"))


if __name__ == "__main__":
    unittest.main()
