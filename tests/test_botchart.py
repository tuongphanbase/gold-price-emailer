"""Tests for botchart.py. This file is copied into the bots by
emailer-dashboard/tools/sync_botkit.py; edit it there, not in a bot."""
import builtins
import hashlib
import io
import os
import sys
import unittest
from contextlib import redirect_stderr
from datetime import date, datetime
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import botchart  # noqa: E402

try:
    import matplotlib  # noqa: F401
    HAS_MATPLOTLIB = True
except ImportError:
    HAS_MATPLOTLIB = False


class ChecksumTest(unittest.TestCase):
    def test_file_matches_its_checksum(self):
        with open(botchart.__file__, encoding="utf-8") as f:
            first, _, rest = f.read().partition("\n")
        self.assertEqual(
            first, "# botchart-sha256: " + hashlib.sha256(rest.encode("utf-8")).hexdigest(),
            "botchart.py was edited by hand. Edit it in emailer-dashboard and run "
            "tools/sync_botkit.py instead.")


class PanelTest(unittest.TestCase):
    def test_one_day_is_not_enough(self):
        self.assertIsNone(botchart.panel("A", []))
        self.assertIsNone(botchart.panel("A", [("2026-12-01 08:00", 1), ("2026-12-01 09:00", 2)]))

    def test_last_value_of_each_day_and_change(self):
        p = botchart.panel("A", [("2026-12-02 10:00", 110), ("2026-12-01 08:00", 90),
                                 ("2026-12-01 20:00", 100), (datetime(2026, 12, 3, 9), "121")])
        self.assertEqual(p["points"], [(date(2026, 12, 1), 100.0), (date(2026, 12, 2), 110.0),
                                       (date(2026, 12, 3), 121.0)])
        self.assertAlmostEqual(p["pct"], 21.0)
        self.assertEqual((p["low"], p["high"]), (100.0, 121.0))

    def test_broken_values_are_dropped(self):
        p = botchart.panel("A", [("2026-12-01", 1), ("2026-12-02", None), ("2026-12-02", "x"),
                                 ("oops", 5), ("2026-12-03", float("nan")), ("2026-12-04", 2)])
        self.assertEqual([v for _, v in p["points"]], [1.0, 2.0])

    def test_window(self):
        pts = [("2026-01-01", 1), ("2026-12-01", 2), ("2026-12-10", 3)]
        self.assertEqual(botchart.panel("A", pts, days=30)["first"], 2.0)
        self.assertIsNone(botchart.panel("A", pts, days=5))

    def test_step_series_holds_its_value(self):
        # Rows only on changes: 5 in force since March, 6 from 1 December.
        p = botchart.panel("A", [("2026-03-01", 5), ("2026-12-01", 6)], days=30,
                           today="2026-12-20", step=True)
        self.assertEqual(p["points"], [(date(2026, 11, 20), 5.0), (date(2026, 12, 1), 6.0),
                                       (date(2026, 12, 20), 6.0)])
        flat = botchart.panel("A", [("2026-03-01", 5)], days=30, today="2026-12-20", step=True)
        self.assertEqual((flat["first"], flat["last"]), (5.0, 5.0))

    def test_zero_start_has_no_percent(self):
        p = botchart.panel("A", [("2026-12-01", 0), ("2026-12-02", 1)])
        self.assertIsNone(p["pct"])
        self.assertIn("A: 1", botchart.summary(p))


class WordsTest(unittest.TestCase):
    def test_vietnamese_summary(self):
        p = botchart.panel("USD", [("2026-12-01", 25000), ("2026-12-05", 26250)], unit="đ")
        self.assertEqual(botchart.summary(p),
                         "USD: 26.250 đ, ▲ +5,0% so với 01/12 (thấp nhất 25.000 đ, cao nhất 26.250 đ)")

    def test_change_can_be_left_out(self):
        p = botchart.panel("Hà Nội", [("2026-12-01", 80), ("2026-12-05", 160)], change=False)
        self.assertEqual(botchart.summary(p), "Hà Nội: 160, từ 01/12 (thấp nhất 80, cao nhất 160)")
        with mock.patch.object(botchart, "draw", return_value=b"png"):
            self.assertNotIn("Xanh là", botchart.email_chart("x", [p])["html"])

    def test_rates_move_in_points(self):
        p = botchart.panel("Fed", [("2026-12-01", 4.5), ("2026-12-05", 4.25)], unit="%", decimals=2)
        self.assertIn("4,25%, ▼ -0,25 điểm %", botchart.summary(p))
        p["numbers"] = "en"
        self.assertIn("4.25%, ▼ -0.25 pts since 01 Dec", botchart.summary(p, "en"))

    def test_detail_and_good_direction(self):
        points = [("2026-12-01", 100), ("2026-12-05", 90)]
        p = botchart.panel("SSD", points, detail="An Phát", good="down")
        self.assertTrue(botchart.summary(p).startswith("SSD (An Phát): 90, ▼ -10,0%"))
        self.assertEqual(botchart._change(p, "vi")[1], botchart._UP)
        self.assertEqual(botchart._change(botchart.panel("SSD", points), "vi")[1], botchart._DOWN)

    def test_caption_says_what_the_colours_mean(self):
        points = [("2026-12-01", 100), ("2026-12-05", 90)]
        own, buy = botchart.panel("Vàng", points), botchart.panel("SSD", points, good="down")
        grey = botchart.panel("Số tin", points, good=None)
        self.assertIn("Xanh là tăng", botchart.legend([own, grey]))
        self.assertIn("Xanh là giảm (có lợi khi mua)", botchart.legend([buy]))
        self.assertNotIn("Xanh", botchart.legend([own, buy]))
        self.assertEqual(botchart._change(grey, "vi"), ("▼ -10,0%", botchart._MUTED))

    def test_brief_and_numbers(self):
        self.assertEqual(botchart.brief([botchart.panel("GBP", [("2026-12-01", 100), ("2026-12-05", 97.3)]), None,
                                         botchart.panel("SGD", [("2026-12-01", 5), ("2026-12-05", 5)])]),
                         "GBP -2,7%, SGD không đổi")
        self.assertEqual((botchart.fmt(26056.81, 2), botchart.signed(1.234), botchart.signed(-0.5, 1)),
                         ("26.056,81", "+1,23", "-0,5"))

    def test_flat(self):
        p = botchart.panel("A", [("2026-12-01", 5), ("2026-12-05", 5)])
        self.assertEqual(botchart.summary(p), "A: 5, không đổi so với 01/12")

    def test_img_tag_escapes_and_carries_the_facts(self):
        p = botchart.panel('<b>"A"', [("2026-12-01", 1), ("2026-12-05", 2)])
        tag = botchart.img_tag("history", [p, None])
        self.assertIn('src="cid:history"', tag)
        self.assertNotIn("<b>", tag)
        self.assertIn("so với 01/12", tag)


class DrawTest(unittest.TestCase):
    PANELS = [botchart.panel("Vàng miếng SJC", [("2026-12-01", 5), ("2026-12-05", 5)], unit="đ"), None,
              botchart.panel("Một cái tên rất dài " * 5, [("2026-12-01", 1), ("2026-12-05", 2)], step=True,
                             detail="Một cửa hàng có tên cũng rất dài")]

    def test_small_moves_do_not_fill_the_height(self):
        def height(low, high, **kw):
            p = botchart.panel("A", [("2026-12-01", low), ("2026-12-05", high)], **kw)
            bottom, top = botchart.scale(p)
            self.assertTrue(bottom <= low <= high <= top)
            return (high - low) / (top - bottom)
        self.assertLess(height(99.9, 100.3), 0.1)
        self.assertAlmostEqual(height(100, 110), 1)
        self.assertAlmostEqual(height(4.5, 4.75, unit="%"), 0.25)
        self.assertEqual(height(5, 5), 0)
        self.assertEqual(height(0, 0), 0)

    @unittest.skipUnless(HAS_MATPLOTLIB, "matplotlib is not installed")
    def test_png(self):
        png = botchart.draw(self.PANELS)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(int.from_bytes(png[16:20], "big"), 952)  # 340 px at 2.8 times density
        from PIL import Image
        self.assertEqual(Image.open(io.BytesIO(png)).convert("RGB").getpixel((0, 0)), (255, 255, 255))

    @unittest.skipUnless(HAS_MATPLOTLIB, "matplotlib is not installed")
    def test_email_chart(self):
        chart = botchart.email_chart("history", self.PANELS, note="Giá bán ra.")
        self.assertTrue(chart["png"])
        self.assertIn('src="cid:history"', chart["html"])
        self.assertIn("Giá bán ra.", chart["html"])
        self.assertEqual(len(chart["text"]), 2)

    def test_email_chart_without_an_image_uses_words(self):
        with mock.patch.object(botchart, "_draw", side_effect=RuntimeError("no font")), \
                redirect_stderr(io.StringIO()):
            chart = botchart.email_chart("history", self.PANELS)
        self.assertIsNone(chart["png"])
        self.assertNotIn("cid:", chart["html"])
        self.assertIn("Vàng miếng SJC: 5 đ", chart["html"])

    def test_email_chart_without_history_says_so(self):
        chart = botchart.email_chart("history", [None])
        self.assertIsNone(chart["png"])
        self.assertIn("Chưa đủ lịch sử", chart["html"])

    def test_nothing_to_draw(self):
        self.assertIsNone(botchart.draw([]))
        self.assertIsNone(botchart.draw([None]))

    def test_no_matplotlib_gives_no_chart_and_no_error(self):
        real_import = builtins.__import__

        def no_matplotlib(name, *args, **kwargs):
            if name.startswith("matplotlib"):
                raise ImportError(name)
            return real_import(name, *args, **kwargs)

        with mock.patch("builtins.__import__", no_matplotlib), redirect_stderr(io.StringIO()) as err:
            self.assertIsNone(botchart.draw(self.PANELS))
        self.assertIn("without it", err.getvalue())


class PageTest(unittest.TestCase):
    def panels(self):
        return [botchart.panel("E5 RON 92", [("2026-12-01", 20000), ("2026-12-10", 20500)], unit="đ",
                               step=True, today="2026-12-20", good="down"),
                botchart.panel("Hôm qua", [("2026-12-20", 5)]),  # one day: left out
                botchart.panel("Lãi", [("2026-12-01", 4.5), ("2026-12-20", 4.5)], unit="%", decimals=2)]

    def test_page_data_has_the_email_words_and_the_points(self):
        data = botchart.page_data(self.panels(), note="Giá vùng 1.")
        self.assertEqual([p["title"] for p in data["panels"]], ["E5 RON 92", "Lãi"])
        fuel, rate = data["panels"]
        self.assertEqual(fuel["value"], "20.500 đ")
        self.assertEqual(fuel["change"], "▲ +2,5%")
        self.assertEqual(fuel["tone"], "bad")  # a rise is bad for something to buy
        self.assertEqual(fuel["since"], "so với 01/12")
        self.assertEqual((fuel["low"], fuel["high"]), ("20.000 đ", "20.500 đ"))
        self.assertTrue(fuel["step"])
        self.assertEqual(fuel["points"][0], ["2026-12-01", 20000.0])
        self.assertEqual(fuel["points"][-1], ["2026-12-20", 20500.0])  # held until today
        self.assertLess(fuel["scale"][0], 20000)
        self.assertEqual(rate["change"], "không đổi")
        self.assertEqual(rate["tone"], "")
        self.assertEqual(rate["low"], "")  # low == high: no range words
        self.assertTrue(data["caption"].startswith("Giá vùng 1."))
        self.assertEqual(data["empty"], "")

    def test_nothing_to_show(self):
        data = botchart.page_data([None])
        self.assertEqual(data["panels"], [])
        self.assertIn("Chưa đủ lịch sử", data["empty"])

    def test_save_page_writes_only_on_change(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "docs", "chart.json")
            self.assertTrue(botchart.save_page(path, self.panels()))
            self.assertFalse(botchart.save_page(path, self.panels()))
            with open(path, encoding="utf-8") as f:
                self.assertEqual(len(json.load(f)["panels"]), 2)
            self.assertTrue(botchart.save_page(path, self.panels()[:1]))

    def test_save_page_never_raises(self):
        with redirect_stderr(io.StringIO()):
            self.assertFalse(botchart.save_page("/proc/no/such/dir/chart.json", self.panels()))


if __name__ == "__main__":
    unittest.main()
