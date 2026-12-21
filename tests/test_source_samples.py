"""Run: python -m unittest discover tests

The bot's page parsers, run against saved copies of the real gold, silver
and exchange-rate pages (tests/fixtures/sources/). See tests/source_samples.py.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import source_samples  # noqa: E402
from test_settings import load  # noqa: E402

emailer = load()


def silver(m):
    result = m.fetch_silver()
    details = m.fetch_silver_details(result["rows"]) if "rows" in result else {}
    return result, details


# Name -> what to fetch. tools/capture_sources.py runs these live.
CHECKS = {
    "giavang.org summary": lambda m: m.fetch_summary(),
    "giavang.org seller pages": lambda m: m.fetch_seller_details(),
    "Silver (giahanghoa.net and brand pages)": silver,
    "World gold price (giavang.org)": lambda m: m.fetch_world_gold(),
    "Vietcombank USD rate (tygiausd.org)": lambda m: m.fetch_vcb_rate(),
}


def vnd_per_luong(text):
    """Gold sites quote either full VND or thousands of VND per lượng."""
    value = emailer._parse_vnd_number(text)
    if value is not None and value < 1_000_000:
        value *= 1000
    return value


class SavedSources(source_samples.SampleTestCase):
    module = emailer
    checks = CHECKS

    def assert_gold_rows(self, rows):
        priced = [r for r in rows if emailer._parse_vnd_number(r["sell"])]
        self.assertGreaterEqual(len(priced), max(1, len(rows) * 0.6), rows[:5])
        for r in priced:
            self.assertTrue(r["label"].strip(), r)

    def test_summary(self):
        tables = self.run_check("giavang.org summary")
        self.assertGreaterEqual(len(tables), 1, "no price table found")
        rows = [r for t in tables for r in t]
        self.assertGreaterEqual(len(rows), 3)
        self.assert_gold_rows(rows)
        sjc = [r for r in rows if "SJC" in r["label"].upper()]
        self.assertTrue(sjc, [r["label"] for r in rows])
        price = vnd_per_luong(sjc[0]["sell"])
        self.assertTrue(30_000_000 <= price <= 600_000_000, sjc[0])

    def test_seller_pages(self):
        details = self.run_check("giavang.org seller pages")
        ok = {name: info for name, info in details.items() if "tables" in info}
        failed = sorted(set(details) - set(ok))
        self.assertGreaterEqual(len(ok), len(emailer.SELLERS) - 1, f"failed: {failed}")
        for name, info in ok.items():
            self.assert_gold_rows([r for t in info["tables"] for r in t])

    def test_silver(self):
        result, details = self.run_check("Silver (giahanghoa.net and brand pages)")
        self.assertIn("rows", result, result.get("error"))
        self.assertGreaterEqual(len(result["rows"]), 3)
        for r in result["rows"]:
            self.assertTrue(r["brand"] and r["product"], r)
        priced = [r for r in result["rows"] if emailer._parse_vnd_number(r["sell"])]
        self.assertGreaterEqual(len(priced), len(result["rows"]) * 0.6)
        for brand in emailer.SILVER_DETAIL_PAGES:
            if brand in details:
                self.assertTrue(details[brand]["products"], brand)

    def test_world_gold(self):
        result = self.run_check("World gold price (giavang.org)")
        self.assertIn("data", result, result.get("error"))
        data = result["data"]
        self.assertTrue(1_000 <= data["xau_usd"] <= 10_000, data)
        self.assertTrue(abs(data["change_pct"]) < 15, data)
        if "implied_usdvnd_rate" in data:
            self.assertTrue(20_000 < data["implied_usdvnd_rate"] < 40_000, data)

    def test_vcb_rate(self):
        result = self.run_check("Vietcombank USD rate (tygiausd.org)")
        self.assertIn("data", result, result.get("error"))
        data = result["data"]
        self.assertTrue(20_000 < data["sell"] < 40_000, data)
        if data["buy"]:
            self.assertLessEqual(data["buy"], data["sell"])


if __name__ == "__main__":
    unittest.main()
