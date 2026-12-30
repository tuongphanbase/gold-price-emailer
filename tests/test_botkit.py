"""Tests for botkit.py. This file is copied into every bot by
emailer-dashboard/tools/sync_botkit.py; edit it there, not in a bot."""
import email
import hashlib
import io
import json
import os
import smtplib
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import botkit  # noqa: E402

import requests  # noqa: E402


class Response:
    def __init__(self, status=200, text="ok", headers=None):
        self.status_code = status
        self.text = text
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}", response=self)


class ChecksumTest(unittest.TestCase):
    def test_file_matches_its_checksum(self):
        path = botkit.__file__
        with open(path, encoding="utf-8") as f:
            first, _, rest = f.read().partition("\n")
        self.assertTrue(first.startswith("# botkit-sha256: "), first)
        expected = hashlib.sha256(rest.encode("utf-8")).hexdigest()
        self.assertEqual(
            first.split(": ", 1)[1], expected,
            "botkit.py was edited by hand. Edit it in emailer-dashboard and run "
            "tools/sync_botkit.py instead.")


class RequireEnvTest(unittest.TestCase):
    def test_returns_values_in_order(self):
        with mock.patch.dict(os.environ, {"A": "1", "B": "2"}):
            self.assertEqual(botkit.require_env("B", "A"), ["2", "1"])

    def test_missing_exits_with_one_message(self):
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"A": "1", "B": ""}, clear=True), redirect_stderr(err):
            with self.assertRaises(SystemExit) as cm:
                botkit.require_env("A", "B", "C")
        self.assertEqual(cm.exception.code, 1)
        self.assertIn("Missing required environment variables: B, C", err.getvalue())


class DraftTest(unittest.TestCase):
    def test_reads_files_and_reports_missing_as_none(self):
        with tempfile.TemporaryDirectory() as d:
            for name, text in [("subject.txt", "Tỷ giá"), ("body.txt", "t"),
                               ("meta.json", json.dumps({"send": True}))]:
                with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                    f.write(text)
            draft = botkit.read_draft(d)
        self.assertEqual(draft, {"meta": {"send": True}, "subject": "Tỷ giá", "text": "t", "html": None})


class BuildEmailTest(unittest.TestCase):
    def test_text_and_html_is_alternative_plain_first(self):
        msg = botkit.build_email("S", "a@x.com", "b@y.com", "plain", "<b>html</b>")
        self.assertEqual(msg.get_content_type(), "multipart/alternative")
        parts = [p.get_content_type() for p in msg.get_payload()]
        self.assertEqual(parts, ["text/plain", "text/html"])
        self.assertEqual((msg["Subject"], msg["From"], msg["To"]), ("S", "a@x.com", "b@y.com"))

    def test_text_only(self):
        msg = botkit.build_email("S", "a", "b", "chỉ chữ", charset="utf-8")
        self.assertEqual(msg.get_content_type(), "text/plain")
        self.assertEqual(msg.get_content_charset(), "utf-8")

    def test_inline_images_are_related(self):
        msg = botkit.build_email("S", "a", "b", "t", "<img src='cid:x'>",
                                 inline_images=[("x", PNG, "x.png")])
        self.assertEqual(msg.get_content_type(), "multipart/related")
        image = msg.get_payload()[1]
        self.assertEqual(image["Content-ID"], "<x>")

    def test_attachments_are_mixed(self):
        msg = botkit.build_email("S", "a", "b", "t", "h", attachments=[("h.csv", b"a,b", "csv")])
        self.assertEqual(msg.get_content_type(), "multipart/mixed")
        self.assertEqual(msg.get_payload()[1].get_filename(), "h.csv")

    def test_same_bytes_as_the_old_hand_built_message(self):
        from email.mime.multipart import MIMEMultipart
        from email.mime.text import MIMEText
        old = MIMEMultipart("alternative")
        old["Subject"], old["From"], old["To"] = "S", "a", "b"
        old.attach(MIMEText("t", "plain"))
        old.attach(MIMEText("h", "html"))
        new = botkit.build_email("S", "a", "b", "t", "h")
        strip = lambda m: [line for line in m.as_string().splitlines() if "boundary" not in line and not line.startswith("--=")]  # noqa: E731
        self.assertEqual(strip(old), strip(new))


PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f"
       b"\x15\xc4\x89\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


class FakeSMTP:
    instances = []
    fail_connect = 0
    fail_login = None

    def __init__(self, host, port, context=None, timeout=None):
        FakeSMTP.instances.append(self)
        if FakeSMTP.fail_connect:
            FakeSMTP.fail_connect -= 1
            raise smtplib.SMTPConnectError(421, "busy")
        self.sent = []
        self.closed = False

    def login(self, user, password):
        if FakeSMTP.fail_login:
            raise FakeSMTP.fail_login

    def send_message(self, msg, from_addr=None, to_addrs=None):
        self.sent.append((from_addr, to_addrs))
        return {}

    def close(self):
        self.closed = True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.closed = True


class SendEmailTest(unittest.TestCase):
    def setUp(self):
        FakeSMTP.instances = []
        FakeSMTP.fail_connect = 0
        FakeSMTP.fail_login = None
        self.msg = botkit.build_email("S", "a@x.com", "b@y.com, c@z.com", "t")
        # Tests run on GitHub Actions too: keep their sends from leaving notices.
        env = mock.patch.dict(os.environ, {"GITHUB_ACTIONS": ""})
        env.start()
        self.addCleanup(env.stop)

    def send(self, **kw):
        with mock.patch.object(botkit.time, "sleep") as sleep, redirect_stderr(io.StringIO()):
            botkit.send_email(self.msg, "a@x.com", "pw", smtp_class=FakeSMTP, **kw)
        return sleep

    def test_sends_to_every_address_in_to(self):
        self.send()
        self.assertEqual(FakeSMTP.instances[0].sent, [("a@x.com", ["b@y.com", "c@z.com"])])
        self.assertTrue(FakeSMTP.instances[0].closed)

    def test_connection_failure_is_retried(self):
        FakeSMTP.fail_connect = 2
        sleep = self.send()
        self.assertEqual(len(FakeSMTP.instances), 3)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [10, 20])
        self.assertEqual(len(FakeSMTP.instances[2].sent), 1)

    def test_gives_up_after_attempts(self):
        FakeSMTP.fail_connect = 5
        with self.assertRaises(smtplib.SMTPConnectError):
            self.send(attempts=2)

    def test_wrong_password_is_not_retried(self):
        FakeSMTP.fail_login = smtplib.SMTPAuthenticationError(535, "bad")
        with self.assertRaises(smtplib.SMTPAuthenticationError):
            self.send()
        self.assertEqual(len(FakeSMTP.instances), 1)
        self.assertTrue(FakeSMTP.instances[0].closed)

    def test_sent_email_leaves_a_notice_on_actions(self):
        self.msg.replace_header("Subject", "Giá vàng\n100%")
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), redirect_stdout(out):
            self.send()
        self.assertEqual(out.getvalue(), "::notice title=bot-sent::Giá vàng 100%25\n")

    def test_no_notice_outside_actions(self):
        out = io.StringIO()
        with redirect_stdout(out):
            self.send()
        self.assertEqual(out.getvalue(), "")

    def test_failed_send_is_not_retried(self):
        class Drops(FakeSMTP):
            def send_message(self, *a, **k):
                raise smtplib.SMTPServerDisconnected("gone")
        with self.assertRaises(smtplib.SMTPServerDisconnected):
            with mock.patch.object(botkit.time, "sleep"):
                botkit.send_email(self.msg, "a", "pw", smtp_class=Drops)
        self.assertEqual(len(FakeSMTP.instances), 1)


class HttpGetTest(unittest.TestCase):
    def get(self, responses, **kw):
        calls = []

        def fake(url, **kwargs):
            calls.append(kwargs)
            r = responses.pop(0)
            if isinstance(r, Exception):
                raise r
            return r

        with mock.patch.object(requests, "get", side_effect=fake), \
                mock.patch.object(botkit.time, "sleep") as sleep, redirect_stderr(io.StringIO()):
            try:
                result = botkit.http_get("http://x", **kw)
            except Exception as e:  # noqa: BLE001
                result = e
        return result, calls, [c.args[0] for c in sleep.call_args_list]

    def test_ok_first_time(self):
        resp, calls, sleeps = self.get([Response(200)], headers={"h": 1}, timeout=7)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(calls, [{"headers": {"h": 1}, "timeout": 7}])
        self.assertEqual(sleeps, [])

    def test_retries_5xx_and_timeouts_with_growing_wait(self):
        resp, calls, sleeps = self.get([Response(503), requests.Timeout("slow"), Response(200)], attempts=3)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(sleeps, [5, 10])

    def test_404_raises_without_retry(self):
        err, calls, _ = self.get([Response(404)], attempts=3)
        self.assertIsInstance(err, requests.HTTPError)
        self.assertEqual(len(calls), 1)

    def test_last_error_is_raised(self):
        err, calls, _ = self.get([Response(502), Response(502)], attempts=2)
        self.assertIsInstance(err, requests.HTTPError)
        self.assertEqual(len(calls), 2)

    def test_per_attempt_timeouts(self):
        _, calls, _ = self.get([requests.ConnectionError("x"), Response(200)], attempts=2, timeout=[15, 30])
        self.assertEqual([c["timeout"] for c in calls], [15, 30])

    def test_retry_after_header(self):
        _, _, sleeps = self.get([Response(429, headers={"Retry-After": "7"}), Response(200)],
                                attempts=2, retry_after_max=60)
        self.assertEqual(sleeps, [7])

    def test_custom_retry_status_and_wait(self):
        _, calls, sleeps = self.get([Response(404), Response(200)], attempts=2,
                                    retry_status=lambda s: s != 403, wait=lambda n, r: 2 * n)
        self.assertEqual((len(calls), sleeps), (2, [2]))

    def test_tls_error_not_retried_unless_fallback(self):
        err, calls, _ = self.get([requests.exceptions.SSLError("bad")], attempts=3, verify="/ca")
        self.assertIsInstance(err, requests.exceptions.SSLError)
        self.assertEqual(calls[0]["verify"], "/ca")
        resp, calls, _ = self.get([requests.exceptions.SSLError("bad"), Response(200)],
                                  verify="/ca", insecure_fallback=True)
        self.assertEqual([c["verify"] for c in calls], ["/ca", False])


class JsonTest(unittest.TestCase):
    def test_round_trip_and_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "state", "s.json")
            self.assertEqual(botkit.load_json(path, {}), {})
            botkit.save_json(path, {"b": "ạ", "a": 1}, indent=None)
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), '{"b": "ạ", "a": 1}')
            self.assertEqual(botkit.load_json(path), {"b": "ạ", "a": 1})
            with open(path, "w") as f:
                f.write("{broken")
            with redirect_stderr(io.StringIO()):
                self.assertEqual(botkit.load_json(path, []), [])
            self.assertEqual(os.listdir(os.path.dirname(path)), ["s.json"])



class DailyDue(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "state", "daily_done.json")

    def tearDown(self):
        self.dir.cleanup()

    def at(self, day, hour):
        from datetime import datetime, timezone, timedelta
        return datetime(2026, 12, day, hour, 30, tzinfo=timezone(timedelta(hours=7)))

    def test_first_run_from_the_hour_then_not_again_that_day(self):
        self.assertFalse(botkit.daily_due(8, self.path, self.at(24, 7)))
        self.assertTrue(botkit.daily_due(8, self.path, self.at(24, 13)))  # 6 hours late still sends
        botkit.mark_daily_done(self.path, self.at(24, 13))
        self.assertFalse(botkit.daily_due(8, self.path, self.at(24, 22)))
        self.assertTrue(botkit.daily_due(8, self.path, self.at(25, 8)))

    def test_github_output(self):
        out = os.path.join(self.dir.name, "out.txt")
        with mock.patch.dict(os.environ, {"GITHUB_OUTPUT": out}), redirect_stdout(io.StringIO()):
            botkit.github_output_daily_due(0, self.path)
            botkit.mark_daily_done(self.path)
            botkit.github_output_daily_due(0, self.path)
        with open(out) as f:
            self.assertEqual(f.read().split(), ["due=true", "due=false"])


class Digest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.dir.name, "docs", "digest.json")

    def tearDown(self):
        self.dir.cleanup()

    def at(self, hour):
        from datetime import datetime, timezone
        return datetime(2026, 12, 30, hour, 0, tzinfo=timezone.utc)

    def test_save_digest(self):
        botkit.save_digest(blocks=[{"type": "lines", "lines": ["a"]}], text=["a"], note="n",
                           link=("Xem", "https://x"), path=self.path, now=self.at(1))
        data = botkit.load_json(self.path)
        self.assertEqual(data["generated_at"], "2026-12-30T01:00:00+00:00")
        self.assertEqual(data["blocks"][0]["lines"], ["a"])
        self.assertEqual((data["note"], data["link"], data["items"]), ("n", ["Xem", "https://x"], []))

    def test_items_keep_their_first_time_and_old_ones_go(self):
        botkit.add_digest_items([{"id": 1, "title": "a"}], keep_hours=10, path=self.path, now=self.at(0))
        botkit.add_digest_items([{"id": 1, "title": "a"}, {"id": 2, "title": "b"}], keep_hours=10,
                                path=self.path, now=self.at(5))
        items = botkit.load_json(self.path)["items"]
        self.assertEqual([(i["id"], i["seen_at"][11:13]) for i in items], [("1", "00"), ("2", "05")])
        botkit.add_digest_items([{"id": 2, "title": "b"}], keep_hours=10, path=self.path, now=self.at(6))
        self.assertEqual(botkit.load_json(self.path)["generated_at"][11:13], "05")  # nothing new: not written
        items = botkit.add_digest_items([], keep_hours=10, path=self.path, now=self.at(12))
        self.assertEqual([i["id"] for i in items], ["2"])
        self.assertEqual(botkit.load_json(self.path)["generated_at"][11:13], "12")


if __name__ == "__main__":
    unittest.main()
