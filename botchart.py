# botchart-sha256: 1cbd5281a92b6fec47b2dd881f1866be75a4dd43bab9bd8fd76e00361cd1a57b
"""botchart: the price-history chart the emailer bots put in their emails.

The original lives in tuongphanbase/emailer-dashboard (botchart.py), next to
botkit.py, and is copied into the bots that draw a chart by
tools/sync_botkit.py. Edit it there, not in a bot: tests/test_botchart.py
fails in a bot whose copy no longer matches the checksum on the first line.

Why a PNG: Gmail (and most webmail) removes inline <svg>, scripts and
<canvas>, so a chart only shows if it is an image. The bots attach it inline
and point at it with <img src="cid:...">, which needs no image hosting.

How to use it:

    panels = [botchart.panel("USD", [("2026-12-01", 26000), ...], unit="đ")]
    chart = botchart.email_chart("history", panels)
    chart["html"]   # the <img> and a caption; the facts in words if it can't be drawn
    chart["text"]   # the same facts as plain-text lines
    chart["png"]    # attach this inline as "history"; None when there is no image

The picture is a list, one row per panel: name, change and value on the left,
the line on the right. It is drawn for a phone (about 340 px wide in the Gmail
app) and shown at most 480 px wide on a computer, so the text stays readable
on both. A bot shows the few series that matter most, about six at most, so
the tables below stay close to the top.

Each row has its own scale, so gold and silver, or USD and JPY, never share an
axis. The scale covers at least MIN_RANGE_PCT of the value: a 0.1% move looks
like nothing happened, which is right, instead of filling the whole height.

Numbers are written the Vietnamese way (26.056,81) in every bot; only an email
in English passes numbers="en". The caption says what green and red mean, since
a fall is good news for something to buy (good="down") and not for something
to own (good="up").

For a bot's status page, save_page("docs/chart.json", panels) writes the same
panels as data, and emailer-dashboard's botchart.js draws them on the page.

A panel needs values on at least two different days. Panels with less are
left out; if none is left, the email says there is not enough history yet.
With a missing or broken matplotlib the email gets the words without the
picture: a chart must never stop an email from going out.
"""

import io
import json
import math
import os
import sys
from datetime import date, datetime, timedelta
from html import escape

DEFAULT_DAYS = 90
MIN_DAYS = 2  # different days with a value, below this there is no line to draw

# The colours of the bots' emails and of theme.css.
_INK, _MUTED, _GRID, _LINE = "#1D2129", "#596170", "#E2E4E8", "#3B5BDB"
_UP, _DOWN = "#1A7F4B", "#C6362B"  # good and bad, see panel(good=...)

# The least a row's scale covers: this share of the value, or this many points
# for a rate in %. A move of half that fills half the height.
MIN_RANGE_PCT = 5
MIN_RANGE_POINTS = 1
SHOWN_WIDTH = 480  # px, at most

_WORDS = {
    "vi": {"since": "so với", "low": "thấp nhất", "high": "cao nhất", "flat": "không đổi", "day": "%d/%m",
           "alt": "Biểu đồ lịch sử",
           "from": "từ", "up": "Xanh là tăng, đỏ là giảm.", "down": "Xanh là giảm (có lợi khi mua), đỏ là tăng.",
           "range": "Số nhỏ là mức thấp nhất và cao nhất.",
           "none": "Chưa đủ lịch sử để vẽ biểu đồ (cần ít nhất 2 ngày có số liệu)."},
    "en": {"since": "since", "low": "low", "high": "high", "flat": "unchanged", "day": "%d %b",
           "alt": "History chart",
           "from": "from", "up": "Green is up, red is down.", "down": "Green is down (good when buying), red is up.",
           "range": "The small numbers are the low and the high.",
           "none": "Not enough history for a chart yet (it needs values on at least 2 days)."},
}


def _to_day(value):
    """date, datetime, "YYYY-MM-DD" or "YYYY-MM-DD HH:MM" -> date."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value)[:10])


def daily_last(points):
    """[(day, value)] sorted by day, keeping the last value given for each day.
    Values that are not finite numbers are dropped."""
    by_day = {}
    for day, value in points:
        try:
            number = float(value)
            key = _to_day(day)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            by_day[key] = number
    return sorted(by_day.items())


def panel(title, points, *, unit="", decimals=0, days=DEFAULT_DAYS, today=None, step=False,
          numbers="vi", detail="", good="up", change=True):
    """One small chart, or None if there is not enough history for it.

    points: (day, value) pairs in time order.
    days: how far back to look from today (default: the last day in points).
    step: the source only stores a row when the value changes. The value then
        holds until the next row (and until today), and the value in force
        when the window opens counts as its first point.
    numbers: "vi" writes 26.056,81 and "en" 26,056.81: use what the rest of
        the email uses.
    detail: a few words after the current value, such as the shop.
    good: "up" draws a rise green and a fall red; "down" the other way round,
        for things to buy; None leaves the change grey.
    change: False leaves the change since the first day out, for values that
        jump around from day to day (air quality), where it says nothing.
    """
    series = daily_last(points)
    if not series:
        return None
    last_day = _to_day(today) if today is not None else series[-1][0]
    start = last_day - timedelta(days=days)
    window = [p for p in series if start <= p[0] <= last_day]
    if step:
        before = [p for p in series if p[0] < start]
        if before and (not window or window[0][0] > start):
            window.insert(0, (start, before[-1][1]))
        if window and window[-1][0] < last_day:
            window.append((last_day, window[-1][1]))
    if len(window) < MIN_DAYS:
        return None
    values = [v for _, v in window]
    first, last = values[0], values[-1]
    return {
        "title": str(title), "points": window, "unit": unit, "decimals": decimals, "step": step, "numbers": numbers, "detail": str(detail or ""), "good": good,
        "change": change,
        "first": first, "last": last, "low": min(values), "high": max(values),
        "since": window[0][0], "pct": (last - first) / abs(first) * 100 if first else None,
    }


def enough(panels):
    """The panels that can be drawn (panel() gives None for the others)."""
    return [p for p in panels or [] if p]


# --- Words ---------------------------------------------------------------------


def fmt(value, decimals=0, numbers="vi"):
    """1234567.5 -> "1.234.568" (vi) or "1,234,568" (en)."""
    text = f"{value:,.{decimals}f}"
    return text if numbers == "en" else text.translate(str.maketrans(",.", ".,"))


def signed(value, decimals=2, numbers="vi"):
    """"+1,23" or "-1,23", for the changes in a bot's own tables."""
    return ("+" if value >= 0 else "") + fmt(value, decimals, numbers)


def _with_unit(value, p):
    unit = p["unit"]
    gap = "" if unit in ("%", "") else " "
    return fmt(value, p["decimals"], p["numbers"]) + gap + unit


def _change(p, lang):
    """(text, colour) of the change over the panel's window."""
    if not p["change"]:
        return "", _MUTED
    diff, pct = p["last"] - p["first"], p["pct"]
    if p["unit"] == "%":  # a rate moves in percentage points, not in percent of itself
        size = round(diff, 2)
        text = f"{fmt(abs(size), 2, p['numbers'])} {'điểm %' if lang == 'vi' else 'pts'}"
    elif pct is None:
        return "", _MUTED
    else:
        size = round(pct, 1)
        text = f"{fmt(abs(size), 1, p['numbers'])}%"
    if not size:
        return _WORDS[lang]["flat"], _MUTED
    colour = _MUTED if not p["good"] else _UP if (size > 0) == (p["good"] == "up") else _DOWN
    return ("▲ +" if size > 0 else "▼ -") + text, colour


def summary(p, lang="vi"):
    """One panel in words: "USD: 26.057 đ, ▲ +0,8% so với 10/10 (thấp nhất ..., cao nhất ...)"."""
    w = _WORDS[lang]
    change, _ = _change(p, lang)
    since = w["since"] if p["change"] else w["from"]
    parts = f"{change} {since} {p['since'].strftime(w['day'])}".strip()
    detail = f" ({p['detail']})" if p["detail"] else ""
    text = f"{p['title']}{detail}: {_with_unit(p['last'], p)}, {parts}"
    if p["low"] != p["high"]:
        text += (f" ({w['low']} {_with_unit(p['low'], p)}, "
                 f"{w['high']} {_with_unit(p['high'], p)})")
    return text


def brief(panels, lang="vi"):
    """Series that are not worth a row, in one line: "GBP -2,7%, SGD không đổi"."""
    parts = []
    for p in enough(panels):
        change, _ = _change(p, lang)
        parts.append(f"{p['title']} {change.lstrip('▲▼ ')}".strip())
    return ", ".join(parts)


def text_lines(panels, lang="vi"):
    """The chart as plain-text lines, for the text part of the email."""
    return ["- " + summary(p, lang) for p in enough(panels)]


def img_tag(content_id, panels, lang="vi"):
    """<img> for the chart attached as content_id. The alt text carries the same
    facts, for readers who block images or use a screen reader."""
    alt = _WORDS[lang]["alt"] + ". " + "; ".join(summary(p, lang) for p in enough(panels))
    # The fixed-layout table keeps the picture from widening the email's own
    # tables past a phone's screen, which would shrink all of the text.
    return ('<table role="presentation" cellpadding="0" cellspacing="0" width="100%" '
            f'style="table-layout:fixed;width:100%;max-width:{SHOWN_WIDTH}px;"><tr><td style="padding:0;">'
            f'<img src="cid:{escape(content_id)}" alt="{escape(alt)}" width="{SHOWN_WIDTH}" '
            f'style="display:block;width:100%;max-width:{SHOWN_WIDTH}px;height:auto;border:0;" /></td></tr></table>')


def legend(panels, lang="vi"):
    """What the colours and the small numbers mean, for the caption."""
    w = _WORDS[lang]
    kinds = {p["good"] for p in panels if p["change"] and p["good"]}
    # With both kinds in one picture, a single sentence would be wrong for one.
    colours = w[kinds.pop()] if len(kinds) == 1 else ""
    ranged = any(p["low"] != p["high"] and not p["detail"] for p in panels)
    return " ".join(x for x in (colours, w["range"] if ranged else "") if x)


def email_chart(content_id, panels, *, lang="vi", note=""):
    """Everything an email needs: {"png", "html", "text"} (see the top of this file).
    note: a sentence put before the caption, such as what the prices are."""
    panels, w = enough(panels), _WORDS[lang]
    small = f'style="margin:8px 0 0;font-size:12px;line-height:1.5;color:{_MUTED};"'
    if not panels:
        return {"png": None, "html": f"<p {small}>{escape(w['none'])}</p>", "text": [w["none"]]}
    png = draw(panels, lang=lang)
    text = text_lines(panels, lang)
    if png:
        caption = " ".join(x for x in (note, legend(panels, lang)) if x)
        html = img_tag(content_id, panels, lang) + f"<p {small}>{escape(caption)}</p>"
    else:
        rows = "".join(f'<div style="padding:3px 0;font-size:13px;color:{_INK};">{escape(summary(p, lang))}</div>'
                       for p in panels)
        html = rows + (f"<p {small}>{escape(note)}</p>" if note else "")
    return {"png": png, "html": html, "text": text}


# --- Status pages ----------------------------------------------------------------


def page_data(panels, *, lang="vi", note=""):
    """The same panels for a bot's status page, as plain data (see save_page).

    The words (values, change, low and high) are written here, the same way
    as in the email, so the page only draws the lines: emailer-dashboard's
    botchart.js reads this and draws one row per panel, as in the email.
    """
    panels, w = enough(panels), _WORDS[lang]
    rows = []
    for p in panels:
        change, colour = _change(p, lang)
        since = w["since"] if p["change"] and change and change != w["flat"] else w["from"]
        bottom, top = scale(p)
        rows.append({
            "title": p["title"], "detail": p["detail"],
            "value": _with_unit(p["last"], p),
            "change": change, "tone": "good" if colour == _UP else "bad" if colour == _DOWN else "",
            "since": f"{since} {p['since'].strftime(w['day'])}",
            "low": _with_unit(p["low"], p) if p["low"] != p["high"] else "",
            "high": _with_unit(p["high"], p) if p["low"] != p["high"] else "",
            "low_word": w["low"], "high_word": w["high"],
            "summary": summary(p, lang),
            "step": bool(p["step"]), "scale": [bottom, top],
            "points": [[d.isoformat(), v] for d, v in p["points"]],
        })
    caption = " ".join(x for x in (note, legend(panels, lang) if panels else "") if x)
    return {"caption": caption, "empty": "" if panels else w["none"], "panels": rows}


def save_page(path, panels, *, lang="vi", note=""):
    """Write page_data() as JSON to path (usually docs/chart.json), only when it
    changed, so a bot commits it only on a real change. Returns True if written.
    Never raises: a status page must never stop a run."""
    try:
        text = json.dumps(page_data(panels, lang=lang, note=note), ensure_ascii=False, indent=1) + "\n"
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                if f.read() == text:
                    return False
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return True
    except Exception as e:  # noqa: BLE001
        print(f"Could not write the status page chart {path} ({type(e).__name__}: {e}).", file=sys.stderr)
        return False


# --- Drawing -------------------------------------------------------------------


def draw(panels, *, lang="vi"):
    """The panels as one PNG (bytes), or None when there is nothing to draw or
    matplotlib is not usable. Never raises."""
    panels = enough(panels)
    if not panels:
        return None
    try:
        return _draw(panels, lang)
    except Exception as e:  # noqa: BLE001 - the email matters more than its chart
        print(f"Could not draw the history chart ({type(e).__name__}: {e}); "
              "sending the email without it.", file=sys.stderr)
        return None


def scale(p):
    """(bottom, top) of a panel's axis: its low to its high, widened around the
    middle when that is less than the least range worth filling the row with."""
    low, high = p["low"], p["high"]
    least = MIN_RANGE_POINTS if p["unit"] == "%" else max(abs(low), abs(high)) * MIN_RANGE_PCT / 100
    middle, half = (low + high) / 2, max(high - low, least) / 2 or 1
    return middle - half, middle + half


def _shorten(text, limit):
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def _draw(panels, lang):
    # Figure and FigureCanvasAgg rather than pyplot: no global state, no display.
    import numpy as np
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.dates import date2num
    from matplotlib.figure import Figure
    from matplotlib.lines import Line2D

    # In px of a phone screen: the picture is about this wide in the Gmail app.
    width, row_h, line_x = 340, 70, 158
    height = row_h * len(panels)
    fig = Figure(figsize=(width / 100, height / 100), dpi=280, facecolor="white")
    canvas = FigureCanvasAgg(fig)
    renderer = canvas.get_renderer()
    w = _WORDS[lang]

    # DejaVu Sans comes with matplotlib and has every Vietnamese letter.
    def label(x, y, text, px, **kw):
        return fig.text(x / width, 1 - y / height, text, **{
            "fontsize": px * 0.72, "color": _MUTED, "fontfamily": "DejaVu Sans", "va": "baseline", **kw})

    def left_edge(artist):
        return artist.get_window_extent(renderer).x0 / fig.dpi * 100

    def fit(x, y, text, px, room, **kw):
        """Write text, shortened until it is at most room px wide."""
        artist = label(x, y, text, px, **kw)
        for limit in range(len(text) - 1, 3, -1):
            if artist.get_window_extent(renderer).width / fig.dpi * 100 <= room:
                break
            artist.set_text(_shorten(text, limit))

    for i, p in enumerate(panels):
        top = i * row_h
        if i:
            y = 1 - top / height
            fig.add_artist(Line2D([0, 1], [y, y], transform=fig.transFigure, color=_GRID, linewidth=0.6))
        change, colour = _change(p, lang)
        since = f"{w['from']} {p['since'].strftime(w['day'])}"
        edge = width
        if change:
            edge = left_edge(label(width, top + 20, change, 12.5, color=colour, ha="right")) - 5
        edge = left_edge(label(edge, top + 20, since, 10.5, ha="right"))
        fit(0, top + 20, p["title"], 13, edge - 8, color=_INK, fontweight="bold")
        fit(0, top + 40, _with_unit(p["last"], p), 13, line_x - 8, color=_INK)
        small = p["detail"]
        if not small and p["low"] != p["high"]:
            small = f"{fmt(p['low'], p['decimals'], p['numbers'])} – {fmt(p['high'], p['decimals'], p['numbers'])}"
        if small:
            fit(0, top + 57, small, 10.5, line_x - 8)

        ax = fig.add_axes([line_x / width, 1 - (top + 61) / height, (width - line_x - 5) / width, 33 / height])
        xs = [date2num(d) for d, _ in p["points"]]
        ys = [v for _, v in p["points"]]
        ax.plot(xs, ys, color=_LINE, linewidth=1.2, solid_joinstyle="round",
                drawstyle="steps-post" if p["step"] else "default", clip_on=False, zorder=3)
        ax.plot(xs[-1:], ys[-1:], "o", color=_LINE, markersize=4, markeredgecolor="white",
                markeredgewidth=0.7, clip_on=False, zorder=4)
        ax.set_ylim(*scale(p))
        ax.set_xlim(xs[0], xs[-1])
        ax.axis("off")

    # Only these colours and their blends into white occur, so a palette of
    # exactly those keeps the look and makes the file about 4 times smaller.
    from PIL import Image  # comes with matplotlib
    inks = [[int(c[i:i + 2], 16) for i in (1, 3, 5)] for c in (_INK, _MUTED, _GRID, _LINE, _UP, _DOWN)]
    blends = [[round(255 + (part - 255) * step / 20) for part in ink] for ink in inks for step in range(1, 21)]
    # Near-whites are left out so the background stays exactly white.
    shades = [255, 255, 255] + [part for blend in blends if min(blend) < 244 for part in blend]
    palette = Image.new("P", (1, 1))
    palette.putpalette(shades)
    canvas.draw()
    image = Image.fromarray(np.asarray(canvas.buffer_rgba())[:, :, :3].copy())
    out = io.BytesIO()
    image.quantize(palette=palette, dither=Image.Dither.NONE).save(out, format="PNG", optimize=True)
    return out.getvalue()
