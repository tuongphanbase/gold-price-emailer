import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import gold_price_emailer as bot  # noqa: E402


class ReportStatusTest(unittest.TestCase):
    def test_annotation_line(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            bot.report_status("warning", "2 nguồn\nlỗi: 50%")
        self.assertEqual(out.getvalue(), "::warning title=bot-status::2 nguồn lỗi: 50%25\n")


class EmptyRunTest(unittest.TestCase):
    def test_no_rows_means_no_email(self):
        with tempfile.TemporaryDirectory() as tmp:
            email_dir = os.path.join(tmp, "email")
            out = io.StringIO()
            with mock.patch.object(bot, "EMAIL_DIR", email_dir), \
                    mock.patch.object(bot, "fetch_summary", return_value=[]), \
                    mock.patch.object(bot, "fetch_seller_details", return_value={"A": {"error": "x"}}), \
                    mock.patch.object(bot, "fetch_silver") as silver, \
                    contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                bot.cmd_generate()
            silver.assert_not_called()
            with open(os.path.join(email_dir, "meta.json")) as f:
                self.assertFalse(json.load(f)["send"])
            self.assertIn("::error title=bot-status::", out.getvalue())


if __name__ == "__main__":
    unittest.main()
