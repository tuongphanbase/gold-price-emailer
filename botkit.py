# botkit-sha256: 9a622735c2e49dfe7425751817a83253365a6f8b6eabb9a76a9672042c21e58e
"""botkit: the helpers every emailer bot needs, kept in one file.

The original lives in tuongphanbase/emailer-dashboard (botkit.py). Every bot
repo has an identical copy next to its main script, so each bot still runs on
its own with nothing extra to install. To change a helper:

1. Edit botkit.py in emailer-dashboard and run its tests.
2. Run `python tools/sync_botkit.py ../` from emailer-dashboard, with the bot
   repos cloned next to it. It copies this file (and tests/test_botkit.py)
   into every bot and refreshes the checksum on the first line.
3. Commit and push each repo.

Don't edit a bot's copy by hand: tests/test_botkit.py in that bot fails when
the file no longer matches its checksum, as a reminder to edit the original.

What is here:
- require_env(): read required environment variables or exit with one message.
- read_draft(): read the email that the "generate" step saved to a folder.
- build_email(): build the MIME message (text, optional HTML, inline images,
  attachments) in the shape the bots already use.
- send_email(): send it through Gmail SMTP, retrying the connection and login
  (never the send itself, so a flaky network can't make a duplicate email).
  On GitHub Actions it then leaves a "bot-sent" notice on the run, which the
  weekly bot report counts.
- http_get(): requests.get with retries, waits and the certifi/insecure TLS
  fallback that several bots had their own copy of.
- load_json() / save_json(): state files, saved atomically so a crash mid-write
  can't leave half a JSON file behind.
- daily_due() / mark_daily_done(): for a once-a-day email. GitHub starts
  scheduled runs hours late or drops them, so such a bot lists several
  times and each scheduled run asks daily_due(): the first run from the
  set hour (local time) does the day's job, the rest of the day skip.
"""

import json
import os
import smtplib
import ssl
import sys
import tempfile
import time
from email.mime.application import MIMEApplication
from email.mime.image import MIMEImage
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

BOTKIT_VERSION = 1

SMTP_HOST = "smtp.gmail.com"
SMTP_SSL_PORT = 465


def _log(message):
    print(message, file=sys.stderr)


# --- Environment ---------------------------------------------------------------


def require_env(*names):
    """Return the values of the named environment variables, in order.

    If any is missing or empty, print "Missing required environment
    variables: A, B" to stderr and exit with status 1 (what every bot's
    cmd_send() already did).
    """
    values = [os.environ.get(name) for name in names]
    missing = [name for name, value in zip(names, values) if not value]
    if missing:
        _log(f"Missing required environment variables: {', '.join(missing)}")
        sys.exit(1)
    return values


def split_recipients(value):
    """'a@x.com, b@y.com' -> ['a@x.com', 'b@y.com'] (blank entries dropped)."""
    return [part.strip() for part in (value or "").split(",") if part.strip()]


# --- Reading the generated email -----------------------------------------------


def read_draft(email_dir, subject="subject.txt", text="body.txt", html="body.html",
               meta="meta.json", encoding="utf-8"):
    """Read what a bot's "generate" step saved to email_dir.

    Returns {"meta", "subject", "text", "html"}; a file that doesn't exist
    gives None (meta.json gives None too, so callers can tell "generate never
    ran" from "generate said don't send").
    """
    def read(name, parse_json=False):
        if not name:
            return None
        path = os.path.join(email_dir, name)
        if not os.path.exists(path):
            return None
        with open(path, encoding=encoding) as f:
            return json.load(f) if parse_json else f.read()

    return {
        "meta": read(meta, parse_json=True),
        "subject": read(subject),
        "text": read(text),
        "html": read(html),
    }


# --- Building and sending ------------------------------------------------------


def build_email(subject, sender, recipient, text, html=None, *, charset=None,
                inline_images=(), attachments=(), outer=None):
    """Build the email message.

    - text only: a single text/plain part.
    - text + html: multipart/alternative (plain first, HTML last, so clients
      that can show HTML do).
    - inline_images: (content_id, bytes, filename) tuples; the alternative part
      is wrapped in multipart/related so <img src="cid:..."> resolves.
    - attachments: (filename, bytes, subtype) tuples; wrapped in
      multipart/mixed.
    charset: None lets the email package choose (us-ascii or utf-8), "utf-8"
    forces it. outer overrides the wrapper's subtype ("related", "mixed").
    """
    def text_part(body, subtype):
        return MIMEText(body, subtype, charset) if charset else MIMEText(body, subtype)

    if html is None:
        body = text_part(text, "plain")
    else:
        body = MIMEMultipart("alternative")
        body.attach(text_part(text, "plain"))
        body.attach(text_part(html, "html"))

    if inline_images or attachments or outer:
        subtype = outer or ("related" if inline_images else "mixed")
        msg = MIMEMultipart(subtype)
        msg.attach(body)
        for content_id, data, filename in inline_images:
            image = MIMEImage(data)
            image.add_header("Content-ID", f"<{content_id}>")
            image.add_header("Content-Disposition", "inline", filename=filename)
            msg.attach(image)
        for filename, data, file_subtype in attachments:
            part = MIMEApplication(data, _subtype=file_subtype)
            part.add_header("Content-Disposition", "attachment", filename=filename)
            msg.attach(part)
    else:
        msg = body

    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = recipient
    return msg


# Errors worth another try while connecting or logging in. A wrong app
# password (SMTPAuthenticationError) is not one of them.
_TRANSIENT_SMTP_ERRORS = (
    smtplib.SMTPConnectError,
    smtplib.SMTPServerDisconnected,
    smtplib.SMTPHeloError,
    TimeoutError,
    ConnectionError,
    OSError,
)


def send_email(msg, sender, password, recipients=None, *, attempts=3, wait=10,
               timeout=60, host=SMTP_HOST, port=SMTP_SSL_PORT, smtp_class=None):
    """Send msg through Gmail's SMTP server (SSL, port 465).

    recipients defaults to the message's To header, split on commas.
    Connecting and logging in are retried up to `attempts` times, waiting
    `wait` seconds more each time. The send itself is never retried: if the
    connection drops mid-send, Gmail may already have the message, and a
    second try could deliver it twice.
    """
    if recipients is None:
        recipients = split_recipients(msg["To"])
    smtp_class = smtp_class or smtplib.SMTP_SSL

    for attempt in range(1, attempts + 1):
        try:
            server = smtp_class(host, port, context=ssl.create_default_context(), timeout=timeout)
            try:
                server.login(sender, password)
            except BaseException:
                _close_quietly(server)
                raise
        except smtplib.SMTPAuthenticationError:
            raise
        except _TRANSIENT_SMTP_ERRORS as e:
            if attempt == attempts:
                raise
            delay = wait * attempt
            _log(f"SMTP connect/login failed ({e}); retrying in {delay}s...")
            time.sleep(delay)
            continue
        with server as connection:
            refused = connection.send_message(msg, from_addr=sender, to_addrs=recipients)
        note_sent(msg)
        return refused


def note_sent(msg):
    """On GitHub Actions, leave a "bot-sent" notice on the run, so
    emailer-dashboard's weekly report can count the emails each bot sent."""
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    subject = " ".join(str(msg["Subject"] or "").split()).replace("%", "%25")
    print(f"::notice title=bot-sent::{subject}", flush=True)


def _close_quietly(server):
    try:
        server.close()
    except Exception:  # noqa: BLE001 - already failing, closing is best effort
        pass


# --- HTTP ----------------------------------------------------------------------


def transient_status(status):
    """429 and 5xx answers are usually worth another try."""
    return status == 429 or status >= 500


def http_get(url, *, params=None, headers=None, timeout=20, attempts=1, wait=5,
             retry_status=transient_status, retry_after_max=None, verify=None,
             insecure_fallback=None, label=None, session=None):
    """GET a URL and return the response (2xx only; anything else raises).

    attempts: total tries. A timeout, dropped connection, or a status for
        which retry_status(status) is true is tried again; anything else
        raises at once. The last failure is raised as it happened.
    timeout: seconds, or a list with one value per attempt (the last value is
        reused if the list is shorter).
    wait: seconds before try n+1 is wait * n, or a function
        wait(attempt, response_or_None) -> seconds.
    retry_after_max: if set, a 429 with a numeric Retry-After header waits
        that long instead (capped at this many seconds).
    verify: passed to requests as is (None leaves requests' default; bots
        pass certifi.where()). A TLS failure is never retried; with
        insecure_fallback=True it is tried once more without verification.
        insecure_fallback=False (rather than None) also prints how to turn
        that fallback on (the bots' ALLOW_INSECURE_SSL_FALLBACK variable).
    label: how the URL is named in retry messages (defaults to the URL).
    session: a requests.Session to use instead of requests.get.
    """
    import requests  # imported here so bots that never fetch don't need it

    get = session.get if session is not None else requests.get
    timeouts = list(timeout) if isinstance(timeout, (list, tuple)) else [timeout]
    name = label or url

    def call(attempt, verify_value):
        kwargs = {"headers": headers, "timeout": timeouts[min(attempt, len(timeouts)) - 1]}
        if params is not None:
            kwargs["params"] = params
        if verify_value is not None:
            kwargs["verify"] = verify_value
        return get(url, **kwargs)

    def pause(attempt, resp, error):
        delay = wait(attempt, resp) if callable(wait) else wait * attempt
        if resp is not None and resp.status_code == 429 and retry_after_max:
            header = resp.headers.get("Retry-After")
            try:
                delay = min(float(header), retry_after_max)
            except (TypeError, ValueError):
                pass
        _log(f"  {name} - {error} - retrying in {delay:g}s...")
        time.sleep(delay)

    for attempt in range(1, attempts + 1):
        try:
            resp = call(attempt, verify)
        except requests.exceptions.SSLError as e:
            _log(f"  TLS verification failed for {name}: {e}")
            if not insecure_fallback:
                if insecure_fallback is False:
                    _log("  Set ALLOW_INSECURE_SSL_FALLBACK=true to retry without verification "
                         "as a last resort.")
                raise
            _log("  ALLOW_INSECURE_SSL_FALLBACK=true - retrying with TLS verification disabled.")
            resp = call(attempt, False)
            resp.raise_for_status()
            return resp
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            if attempt == attempts:
                raise
            pause(attempt, None, e)
            continue

        if resp.status_code >= 400 and attempt < attempts and retry_status(resp.status_code):
            pause(attempt, resp, f"HTTP {resp.status_code}")
            continue
        resp.raise_for_status()
        return resp


# --- Once a day ------------------------------------------------------------------

DAILY_FILE = os.path.join("state", "daily_done.json")


def _local_now(now=None, tz=None):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    zone = ZoneInfo(tz or os.environ.get("TIMEZONE") or "Asia/Ho_Chi_Minh")
    return now.astimezone(zone) if now else datetime.now(zone)


def daily_due(from_hour, path=DAILY_FILE, now=None, tz=None):
    """True when it is from_hour or later today (local time, TIMEZONE or
    Asia/Ho_Chi_Minh) and the day's job is not marked done yet."""
    now = _local_now(now, tz)
    done = load_json(path, default=None) or {}
    return now.hour >= from_hour and done.get("date") != now.date().isoformat()


def mark_daily_done(path=DAILY_FILE, now=None, tz=None):
    """Remember that today's job is done (email sent, or nothing to send), so
    the later scheduled runs of the day skip."""
    now = _local_now(now, tz)
    save_json(path, {"date": now.date().isoformat(), "at": now.isoformat(timespec="seconds")})


def github_output_daily_due(from_hour, path=DAILY_FILE):
    """For a workflow step: writes due=true/false to $GITHUB_OUTPUT (and prints it)."""
    due = daily_due(from_hour, path)
    line = f"due={'true' if due else 'false'}"
    print(line if due else f"{line} (today's job is done, or it is before {from_hour}:00)")
    out = os.environ.get("GITHUB_OUTPUT")
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    return due


# --- State files ---------------------------------------------------------------


def load_json(path, default=None):
    """Read a JSON file; a missing or unreadable file gives `default`."""
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError) as e:
        _log(f"Could not read {path} ({e}); starting from empty.")
        return default


def save_json(path, data, *, indent=2, ensure_ascii=False, sort_keys=False,
              trailing_newline=False):
    """Write JSON to path atomically (a temp file in the same folder, then
    rename), creating the folder if needed. The options match json.dump's,
    so a bot's state file keeps exactly the format it had."""
    folder = os.path.dirname(path) or "."
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", suffix=".json", dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent, ensure_ascii=ensure_ascii, sort_keys=sort_keys)
            if trailing_newline:
                f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
