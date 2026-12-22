"""Saved copies of the real source pages, and the tools to record and replay them.

tools/capture_sources.py runs every check in tests/test_source_samples.py
against the live sites and saves each HTTP answer the bot got, unchanged,
under tests/fixtures/sources/. The tests then run the same checks with
those saved answers served in place of the network, so a parser change that
breaks on a real page fails here first. The "Check sources" workflow does
the same against fresh copies every day, so a site that changes its layout
turns that workflow red before the bot sends a wrong or empty email.

Nothing here sends email or needs a secret.
"""
import contextlib
import gzip
import inspect
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest import mock
from urllib.parse import parse_qsl, urlsplit

import requests
from requests.structures import CaseInsensitiveDict

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DIR = os.path.join(HERE, "fixtures", "sources")
MANIFEST = "manifest.json"
KEPT_HEADERS = ("content-type", "location", "retry-after", "last-modified")
_REAL_REQUEST = requests.sessions.Session.request


def sample_dir():
    """Where the saved answers live; the workflow points this at a fresh copy."""
    return os.environ.get("SOURCE_SAMPLES_DIR") or DEFAULT_DIR


def _body_text(value):
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, (dict, list, tuple)):
        return json.dumps(value, sort_keys=True, default=str)
    return str(value)


def request_key(method, url, params=None, data=None, json_body=None):
    """One stable string per request: method, full URL with its query, body."""
    prepared = requests.Request((method or "GET").upper(), url, params=params).prepare()
    key = f"{prepared.method} {prepared.url}"
    body = _body_text(json_body if json_body is not None else data)
    if body:
        key += " " + body
    return key


def _write(path, data):
    # Saved gzipped: real pages are large and compress about tenfold.
    with gzip.open(path, "wb", compresslevel=9) as f:
        f.write(data)


def _read(path):
    with gzip.open(path, "rb") as f:
        return f.read()


def call_key(name, args):
    return f"CALL {name} {args[0] if args else ''}"


def _path_of(key):
    method, _, rest = key.partition(" ")
    url = rest.split(" ", 1)[0]
    parts = urlsplit(url)
    return f"{method} {parts.scheme}://{parts.netloc}{parts.path}"


def _parts_of(key):
    """The query pairs and body of a request key, as a set to compare."""
    _, _, rest = key.partition(" ")
    url, _, body = rest.partition(" ")
    parts = set(parse_qsl(urlsplit(url).query, keep_blank_values=True))
    if body:
        parts.add(("body", body))
    return parts


def _split_args(args, kwargs):
    params = kwargs.get("params", args[0] if len(args) > 0 else None)
    data = kwargs.get("data", args[1] if len(args) > 1 else None)
    return params, data, kwargs.get("json")


@contextlib.contextmanager
def _in_scratch_dir():
    """Run a check from a throwaway folder, so debug files and state the bot
    writes never land in the repository."""
    cwd = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        try:
            yield
        finally:
            os.chdir(cwd)


class Recorder:
    """Lets every request through and keeps a copy of each answer."""

    def __init__(self, out_dir):
        self.out_dir = out_dir
        self.responses = {}
        self.current = None

    def _slug(self, url):
        parts = urlsplit(url)
        text = re.sub(r"[^A-Za-z0-9]+", "-", parts.netloc + parts.path).strip("-")
        return text[:60] or "response"

    def _ext(self, content_type):
        content_type = (content_type or "").lower()
        for marker, ext in (("json", "json"), ("html", "html"), ("xml", "xml"),
                            ("csv", "csv"), ("pdf", "pdf"), ("text", "txt")):
            if marker in content_type:
                return ext
        return "bin"

    def save(self, key, resp):
        index = len(self.responses) + 1
        if key in self.responses:
            index = int(self.responses[key]["file"].split("-", 1)[0])
        headers = {h: resp.headers[h] for h in KEPT_HEADERS if h in resp.headers}
        name = f"{index:03d}-{self._slug(resp.url or key.split(' ')[1])}.{self._ext(headers.get('content-type'))}.gz"
        _write(os.path.join(self.out_dir, name), resp.content)
        self.responses[key] = {
            "file": name,
            "status": resp.status_code,
            "url": resp.url,
            "encoding": resp.encoding,
            "headers": headers,
        }
        if self.current is not None and key not in self.current:
            self.current.append(key)

    def request(self, session, method, url, *args, **kwargs):
        resp = _REAL_REQUEST(session, method, url, *args, **kwargs)
        params, data, json_body = _split_args(args, kwargs)
        self.save(request_key(method, url, params, data, json_body), resp)
        return resp

    def wrap(self, name, func):
        """Record what a page-loading function (such as a headless-browser
        render) returns, for pages that plain requests can't read."""
        def keep(args, text):
            key = call_key(name, args)
            index = len(self.responses) + 1
            file = f"{index:03d}-{name}-{self._slug(str(args[0]) if args else name)}.html.gz"
            _write(os.path.join(self.out_dir, file), text.encode("utf-8"))
            self.responses[key] = {"file": file, "status": 200, "call": name}
            if self.current is not None and key not in self.current:
                self.current.append(key)
            return text

        if inspect.iscoroutinefunction(func):
            async def recorded_async(*args, **kwargs):
                return keep(args, await func(*args, **kwargs))
            return recorded_async

        def recorded(*args, **kwargs):
            return keep(args, func(*args, **kwargs))
        return recorded


def _patch_functions(module, names, make):
    return [mock.patch.object(module, name, make(name, getattr(module, name))) for name in names]


def capture(checks, module, out_dir=None, functions=()):
    """Run each check live, saving every answer; return the manifest.

    A check counts as "answered" when at least one site answered it with a
    page (HTTP status below 400); the tests then run it from the saved
    answers, so a page the bot can no longer read fails the tests. A check
    whose sites all failed or refused is "unreachable", and its tests are
    skipped with a warning instead: that is a network problem, not a layout
    change."""
    out_dir = out_dir or sample_dir()
    if os.path.isdir(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir)
    recorder = Recorder(out_dir)

    def patched(session, method, url, *args, **kwargs):
        return recorder.request(session, method, url, *args, **kwargs)

    results = {}
    for name, check in checks.items():
        recorder.current = []
        started = time.time()
        try:
            with contextlib.ExitStack() as stack:
                stack.enter_context(mock.patch.object(requests.sessions.Session, "request", patched))
                for p in _patch_functions(module, functions, recorder.wrap):
                    stack.enter_context(p)
                stack.enter_context(_in_scratch_dir())
                check(module)
            error = None
        except Exception as exc:  # a failed source is reported, not fatal
            error = f"{type(exc).__name__}: {exc}"[:500]
        answered = any(recorder.responses[k]["status"] < 400 for k in recorder.current)
        status = "answered" if answered else "unreachable"
        results[name] = {
            "status": status,
            "error": error,
            "seconds": round(time.time() - started, 1),
            "requests": recorder.current,
        }
        print(f"[{status}] {name} ({len(recorder.current)} answer(s)){': ' + error if error else ''}")
    manifest = {
        "captured_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "checks": results,
        "responses": recorder.responses,
    }
    with open(os.path.join(out_dir, MANIFEST), "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1, sort_keys=True)
    return manifest


def load_manifest(directory=None):
    path = os.path.join(directory or sample_dir(), MANIFEST)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


class Replayer:
    """Serves saved answers; anything not saved acts like a site that is down."""

    def __init__(self, directory, manifest):
        self.directory = directory
        self.responses = manifest.get("responses", {})
        self.by_path = {}
        for key in self.responses:
            self.by_path.setdefault(_path_of(key), []).append(key)

    def find(self, key):
        if key in self.responses:
            return self.responses[key]
        # Query strings that carry a date, a timestamp or a random id differ
        # between runs: take the saved answer for the same path whose query
        # and body share the most with this request, when one clearly does.
        same_path = self.by_path.get(_path_of(key), [])
        if len(same_path) == 1:
            return self.responses[same_path[0]]
        wanted = _parts_of(key)
        scored = sorted(((len(wanted & _parts_of(k)), k) for k in same_path), reverse=True)
        if scored and scored[0][0] > 0 and (len(scored) == 1 or scored[0][0] > scored[1][0]):
            return self.responses[scored[0][1]]
        return None

    def wrap(self, name, func):
        def replayed(*args, **kwargs):
            entry = self.responses.get(call_key(name, args))
            if entry is None:
                raise RuntimeError(f"no saved sample for {name}{args[:1]}")
            return _read(os.path.join(self.directory, entry["file"])).decode("utf-8")

        if inspect.iscoroutinefunction(func):
            async def replayed_async(*args, **kwargs):
                return replayed(*args, **kwargs)
            return replayed_async
        return replayed

    def request(self, session, method, url, *args, **kwargs):
        params, data, json_body = _split_args(args, kwargs)
        key = request_key(method, url, params, data, json_body)
        entry = self.find(key)
        if entry is None:
            raise requests.ConnectionError(f"no saved sample for {key[:200]}")
        resp = requests.Response()
        resp.status_code = entry["status"]
        resp._content = _read(os.path.join(self.directory, entry["file"]))
        resp.headers = CaseInsensitiveDict(entry.get("headers") or {})
        resp.encoding = entry.get("encoding")
        resp.url = entry.get("url") or url
        resp.reason = "OK" if resp.status_code < 400 else "Error"
        resp.request = requests.Request((method or "GET").upper(), url).prepare()
        return resp


class SampleTestCase(unittest.TestCase):
    """Base class: run_check() runs a check against the saved answers."""

    module = None
    checks = {}
    recorded_functions = ()

    @classmethod
    def setUpClass(cls):
        cls.samples_dir = sample_dir()
        cls.manifest = load_manifest(cls.samples_dir)

    def run_check(self, name):
        if not self.manifest:
            self.skipTest("no saved source samples yet (run tools/capture_sources.py)")
        info = self.manifest.get("checks", {}).get(name)
        if not info or info.get("status") != "answered":
            reason = (info or {}).get("error") or "not captured"
            print(f"::warning::{name}: the site did not answer ({reason})", file=sys.stderr)
            self.skipTest(f"{name}: the site did not answer ({reason})")
        replayer = Replayer(self.samples_dir, self.manifest)

        def patched(session, method, url, *args, **kwargs):
            return replayer.request(session, method, url, *args, **kwargs)

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(requests.sessions.Session, "request", patched))
            stack.enter_context(mock.patch("time.sleep", lambda *_: None))
            for p in _patch_functions(self.module, self.recorded_functions, replayer.wrap):
                stack.enter_context(p)
            stack.enter_context(_in_scratch_dir())
            return self.checks[name](self.module)
