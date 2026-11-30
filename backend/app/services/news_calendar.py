"""The economic calendar, with history, for gating trades on scheduled news.

This is a different thing from `econ_calendar.py`, which answers "what is coming
up" for the dashboard from FRED and the Bank of Russia. That one is
forward-looking, date-only and aimed at MOEX and US equities. It cannot be
backtested: it carries no release times and no past values.

This module carries the calendar MetaQuotes ships inside the terminal — the same
rows the Economic Calendar tab shows — fetched over HTTP so the harness can read
history offline. That identity matters: whatever gets measured here is what an
advisor would actually see live, rather than a second calendar that happens to
disagree with the terminal at the moment a trade is placed.

Two facts about the feed were established by measurement, not assumed:

  * Timestamps are UTC. Nonfarm Payrolls comes back at 12:30 in June and 13:30
    in January, which is 08:30 New York in both — so the feed is not shifting
    with US daylight saving, and is not local time.
  * MetaQuotes-Demo keeps server time on EET: UTC+2 in winter, UTC+3 in summer.
    Bars from `copy_rates_from_pos` are stamped in that server time, so aligning
    them with this calendar needs the DST-aware conversion in `server_to_utc`,
    not a fixed offset. `scripts/news_align_check.py` verifies the alignment
    against real volatility rather than trusting the arithmetic.
"""

from __future__ import annotations

import csv
import gzip
import io
import logging
import os
import re
import tempfile
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

STORE_PATH = Path(__file__).resolve().parents[3] / "news_calendar.csv.gz"

CONTENT_URL = "https://www.mql5.com/en/economic-calendar/content"
# The endpoint is the calendar widget's own backend and answers to a browser-like
# request. The bitmasks are the widget's: 15 selects every importance level, 127
# every currency. Narrowing them server-side would save bandwidth and cost the
# ability to re-slice the cache without re-downloading.
_IMPORTANCE_MASK = "15"
_CURRENCY_MASK = "127"

TIMEOUT = 45.0
_UA = {
    "User-Agent": "WinExtraFlow/1.0 (research backtest)",
    "X-Requested-With": "XMLHttpRequest",
}

# Only these are kept. Low-importance rows are four fifths of the feed and no
# plausible gate acts on them; dropping them turns a 60 MB cache into 2 MB.
KEPT_IMPORTANCE = ("high", "medium")

# TimeMode 0 means the release carries a real clock time. 1 and 3 are all-day
# entries — bank holidays, multi-day summits — which cannot anchor a window of
# minutes. They are stored (a holiday is worth knowing) and excluded from
# minute-level blackouts by `windows`.
TIMED = 0

COLUMNS = ("ts", "currency", "importance", "timed", "event",
           "actual", "forecast", "previous")


@dataclass(frozen=True)
class Event:
    ts: datetime          # UTC, timezone-aware
    currency: str         # "USD", "EUR", ... or "ALL"
    importance: str       # "high" | "medium"
    timed: bool           # False for all-day entries
    event: str
    actual: str
    forecast: str
    previous: str

    @property
    def epoch(self) -> float:
        return self.ts.timestamp()


# ── Download ───────────────────────────────────────────────────────────────

def _month_bounds(y: int, m: int) -> tuple[str, str]:
    nxt = (y + 1, 1) if m == 12 else (y, m + 1)
    return (f"{y:04d}-{m:02d}-01T00:00:00",
            f"{nxt[0]:04d}-{nxt[1]:02d}-01T00:00:00")


# The endpoint rate-limits a bulk history pull, first with 403 and then by
# dropping the connection outright. It recovers on its own within minutes, so
# the fix is to ask slowly and wait longer each refusal. Both failure shapes
# have to be retried: an early version only handled status codes and died on
# the first dropped connection.
THROTTLE_S = 3.0
RETRY_WAITS = (15, 60, 180, 420, 900)
_RETRY_EXC = (httpx.RemoteProtocolError, httpx.ConnectError,
              httpx.ReadError, httpx.ReadTimeout, httpx.ConnectTimeout)


def proxy_url() -> str | None:
    """The project's SOCKS5 proxy, when one is configured.

    A bulk history pull from one address gets that address blocked: after
    roughly a hundred requests the host stopped answering altogether — not 403
    any more, the connection simply dropped, and a plain GET of the calendar
    page failed with it while every other site still answered. The same
    request through the proxy already configured here for Telegram returned
    200 immediately.

    So this is not an optimisation. Without it the download cannot finish, and
    the retry loop above would spend an hour discovering that.
    """
    try:
        from app.config import settings
    except Exception:                 # pragma: no cover - settings optional
        return None
    host = getattr(settings, "socks5_host", "") or ""
    port = getattr(settings, "socks5_port", 0) or 0
    if not host or not port:
        return None
    user = getattr(settings, "socks5_user", "") or ""
    pw = getattr(settings, "socks5_pass", "") or ""
    auth = f"{quote(user, safe='')}:{quote(pw, safe='')}@" if user else ""
    return f"socks5://{auth}{host}:{port}"


def _client(use_proxy: bool = True) -> httpx.Client:
    px = proxy_url() if use_proxy else None
    if px:
        try:
            return httpx.Client(timeout=TIMEOUT, follow_redirects=True, proxy=px)
        except Exception as exc:      # socksio missing, bad URL, ...
            logger.warning("SOCKS5 недоступен (%s), иду напрямую", exc)
    return httpx.Client(timeout=TIMEOUT, follow_redirects=True)


def fetch_month(y: int, m: int, client: httpx.Client | None = None) -> list[Event]:
    """One month of calendar. Raises once the retries are spent, so a gap is loud."""
    start, end = _month_bounds(y, m)
    owned = client is None
    c = client or _client()
    try:
        rows = None
        for attempt in range(len(RETRY_WAITS) + 1):
            last = attempt >= len(RETRY_WAITS)
            try:
                r = c.post(CONTENT_URL, headers=_UA, data={
                    "date_mode": "0", "from": start, "to": end,
                    "importance": _IMPORTANCE_MASK, "currencies": _CURRENCY_MASK,
                })
            except _RETRY_EXC as exc:
                if last:
                    raise
                wait = RETRY_WAITS[attempt]
                logger.info("calendar %04d-%02d: %s, пауза %ds",
                            y, m, type(exc).__name__, wait)
                time.sleep(wait)
                continue
            if r.status_code in (403, 429, 503) and not last:
                wait = RETRY_WAITS[attempt]
                logger.info("calendar %04d-%02d: HTTP %d, пауза %ds",
                            y, m, r.status_code, wait)
                time.sleep(wait)
                continue
            r.raise_for_status()
            rows = r.json()
            break
        if rows is None:                       # pragma: no cover - defensive
            raise RuntimeError(f"calendar {y:04d}-{m:02d}: retries exhausted")
    finally:
        if owned:
            c.close()

    out: list[Event] = []
    for row in rows:
        imp = (row.get("Importance") or "").lower()
        if imp not in KEPT_IMPORTANCE:
            continue
        ms = row.get("ReleaseDate")
        if not isinstance(ms, (int, float)):
            continue
        out.append(Event(
            ts=datetime.fromtimestamp(ms / 1000.0, timezone.utc),
            currency=(row.get("CurrencyCode") or "ALL").upper(),
            importance=imp,
            timed=(row.get("TimeMode") == TIMED),
            event=(row.get("EventName") or "").strip(),
            actual=str(row.get("ActualValue") or "").strip(),
            forecast=str(row.get("ForecastValue") or "").strip(),
            previous=str(row.get("PreviousValue") or "").strip(),
        ))
    return out


def months_between(start: date, end: date) -> list[tuple[int, int]]:
    out, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        out.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def fetch_range(start: date, end: date, skip: set[tuple[int, int]] | None = None,
                on_month=None) -> list[Event]:
    """Every kept event from `start` to `end`, month by month.

    `skip` lets a resumed download leave months already in the cache alone, and
    `on_month` is called after each one so the caller can checkpoint — a refusal
    two hours into a download should not cost the whole download.
    """
    skip = skip or set()
    out: list[Event] = []
    todo = [ym for ym in months_between(start, end) if ym not in skip]
    for i, (y, m) in enumerate(todo):
        with _client() as c:
            got = fetch_month(y, m, c)
        out.extend(got)
        logger.info("calendar %04d-%02d: %d events", y, m, len(got))
        if on_month:
            on_month(y, m, got)
        if i + 1 < len(todo):
            time.sleep(THROTTLE_S)
    out.sort(key=lambda e: (e.ts, e.currency, e.event))
    return out


def merge(*groups: list[Event]) -> list[Event]:
    """Union of several event lists, later groups winning on a collision.

    A month re-downloaded after a revision should replace its old rows, not sit
    beside them — identity is (timestamp, currency, event name).
    """
    by_key: dict[tuple[float, str, str], Event] = {}
    for group in groups:
        for e in group:
            by_key[(e.epoch, e.currency, e.event)] = e
    return sorted(by_key.values(), key=lambda e: (e.ts, e.currency, e.event))


# ── Cache ──────────────────────────────────────────────────────────────────

def save(events: list[Event], path: Path | None = None) -> Path:
    """Write the cache atomically; a half-written calendar is worse than none."""
    path = Path(path) if path else STORE_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(COLUMNS)
    for e in events:
        w.writerow([f"{e.epoch:.0f}", e.currency, e.importance,
                    "1" if e.timed else "0", e.event,
                    e.actual, e.forecast, e.previous])
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(gzip.compress(buf.getvalue().encode("utf-8"), mtime=0))
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path


def load(path: Path | None = None) -> list[Event]:
    """Read the cache. Missing or unreadable means empty, never an exception —
    a backtest that cannot find the calendar should report "no calendar", not
    die halfway through a sweep."""
    path = Path(path) if path else STORE_PATH
    if not path.exists():
        return []
    try:
        with gzip.open(path, "rt", encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
    except Exception as exc:
        logger.warning("news calendar unreadable at %s: %s", path, exc)
        return []
    out: list[Event] = []
    for r in rows:
        try:
            ts = datetime.fromtimestamp(float(r["ts"]), timezone.utc)
        except (KeyError, TypeError, ValueError):
            continue
        out.append(Event(
            ts=ts, currency=r.get("currency", "ALL"),
            importance=r.get("importance", "medium"),
            timed=r.get("timed") == "1",
            event=r.get("event", ""),
            actual=r.get("actual", ""), forecast=r.get("forecast", ""),
            previous=r.get("previous", ""),
        ))
    out.sort(key=lambda e: e.ts)
    return out


# ── Server time ────────────────────────────────────────────────────────────
#
# MetaTrader hands out naive timestamps in the broker's own zone. MetaQuotes-Demo
# runs EET, so the offset is +2 in winter and +3 in summer and a constant would
# put every summer window an hour off — an hour being long enough to miss the
# release entirely and blackout an unrelated stretch instead.

try:                                  # pragma: no cover - stdlib on 3.9+
    from zoneinfo import ZoneInfo
    _EET = ZoneInfo("Europe/Athens")  # EET/EEST, the zone MetaQuotes-Demo keeps
except Exception:                     # pragma: no cover
    _EET = None


def server_to_utc(naive_epoch: float, tz=None) -> float:
    """A bar's server stamp as a true UTC epoch.

    MetaTrader reports bar times as an epoch computed from the server's wall
    clock, so reading it as UTC overstates the moment by the server's offset.
    """
    tz = tz or _EET
    if tz is None:                    # pragma: no cover - no tzdata available
        return naive_epoch - 2 * 3600
    wall = datetime.fromtimestamp(naive_epoch, timezone.utc).replace(tzinfo=None)
    return wall.replace(tzinfo=tz).timestamp()


def utc_to_server(utc_epoch: float, tz=None) -> float:
    """The inverse: a true UTC instant as the epoch MetaTrader labels it with.

    Needed because `copy_ticks_range` and `copy_rates_range` read the datetime
    they are given as UTC and then compare it against stamps that are really
    server wall clock. Asking for ticks "at 13:30 UTC" therefore lands two or
    three hours away from the release unless the request is converted first.
    """
    tz = tz or _EET
    if tz is None:                    # pragma: no cover - no tzdata available
        return utc_epoch + 2 * 3600
    wall = datetime.fromtimestamp(utc_epoch, tz)
    return wall.replace(tzinfo=timezone.utc).timestamp()


def server_dt(utc_dt: datetime, tz=None) -> datetime:
    """`utc_to_server` for a datetime, ready to hand to MetaTrader."""
    return datetime.fromtimestamp(utc_to_server(utc_dt.timestamp(), tz),
                                  timezone.utc)


# ── Which calendar belongs to which instrument ─────────────────────────────

def currencies_for(symbol: str) -> set[str]:
    """The currencies whose releases move this symbol.

    Forex only, deliberately. This module is built for the MT5 advisors, and
    claiming a Bank of Japan decision moves SBER would be the same noise-dressed
    -as-diligence that `econ_calendar._countries_for` already avoids.
    """
    s = re.sub(r"[^A-Z]", "", symbol.upper())
    if len(s) < 6:
        return set()
    return {s[:3], s[3:6]}


# ── Blackout windows ───────────────────────────────────────────────────────

def windows(events: list[Event], symbol: str, before_min: float, after_min: float,
            importance: str = "high") -> list[tuple[float, float]]:
    """Merged [start, end] UTC epochs during which `symbol` should not be entered.

    Overlapping windows are merged, so two releases ten minutes apart produce one
    window rather than two that a caller might double-count.
    """
    want = currencies_for(symbol)
    if not want:
        return []
    levels = {"high"} if importance == "high" else {"high", "medium"}

    raw: list[tuple[float, float]] = []
    for e in events:
        if not e.timed or e.importance not in levels:
            continue
        # "ALL" is reserved for things like OPEC and G20 that have no single
        # currency; they move everything or nothing, so they count for any pair.
        if e.currency != "ALL" and e.currency not in want:
            continue
        raw.append((e.epoch - before_min * 60.0, e.epoch + after_min * 60.0))

    raw.sort()
    merged: list[tuple[float, float]] = []
    for lo, hi in raw:
        if merged and lo <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], hi))
        else:
            merged.append((lo, hi))
    return merged


def in_window(ts: float, merged: list[tuple[float, float]]) -> bool:
    """Is this UTC epoch inside a merged window? Binary search — the harness
    asks this once per bar across hundreds of thousands of bars."""
    lo, hi = 0, len(merged)
    while lo < hi:
        mid = (lo + hi) // 2
        a, b = merged[mid]
        if ts < a:
            hi = mid
        elif ts > b:
            lo = mid + 1
        else:
            return True
    return False


# ── Reading a release ──────────────────────────────────────────────────────

_NUM = re.compile(r"^\s*[<>~]?\s*([-+]?\d[\d\s,]*\.?\d*)\s*([KMBT])?\s*%?\s*$")
_SCALE = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}


def parse_value(raw: str) -> float | None:
    """A calendar figure as a number, or None when it is not one.

    Values arrive as display strings — "223K", "1.9%", "-0.3%", "$12.3B",
    "1 234". Everything is reduced to a plain float; the unit is irrelevant
    because only the difference against the same event's own forecast is used,
    and both carry the same unit.
    """
    if raw is None:
        return None
    s = str(raw).strip()
    if not s:
        return None
    s = s.replace("−", "-")                  # unicode minus
    s = re.sub(r"[$€£¥₽]", "", s)
    m = _NUM.match(s)
    if not m:
        return None
    body = m.group(1).replace(" ", "").replace(" ", "").replace(",", "")
    try:
        val = float(body)
    except ValueError:
        return None
    if m.group(2):
        val *= _SCALE[m.group(2)]
    return val


# How a positive surprise reads for the currency it belongs to. +1 means
# "actual above forecast strengthens this currency", -1 the reverse.
#
# This map IS the "we understand how the news will land" test: an event that is
# not on it gets no trade, however large the surprise. The entries are textbook
# macro rather than anything fitted to this data — a hotter CPI pulls rate
# expectations up and the currency with them; a higher unemployment rate or a
# bigger jobless-claims print does the opposite. Keys are matched as
# case-insensitive substrings of the event name, longest first, so "Core CPI"
# and "Unemployment Rate" resolve before the shorter patterns.
#
# The honest caveat, recorded here rather than buried: the inflation sign flips
# in a growth scare, when a hot print reads as a recession risk instead of a
# hike. This map has no regime term, so it is wrong some of the time by
# construction. That is exactly what the measurement is for.
DIRECTION = {
    "interest rate decision": +1,
    "official bank rate": +1,
    "deposit facility rate": +1,
    "federal funds rate": +1,
    "policy rate": +1,
    "unemployment rate": -1,
    "unemployment claims": -1,
    "initial jobless claims": -1,
    "continuing jobless claims": -1,
    "nonfarm payrolls": +1,
    "non-farm payrolls": +1,
    "employment change": +1,
    "average hourly earnings": +1,
    "core cpi": +1,
    "cpi": +1,
    "core pce": +1,
    "pce price index": +1,
    "ppi": +1,
    "core ppi": +1,
    "inflation rate": +1,
    "gdp": +1,
    "retail sales": +1,
    "core retail sales": +1,
    "industrial production": +1,
    "durable goods orders": +1,
    "manufacturing pmi": +1,
    "services pmi": +1,
    "composite pmi": +1,
    "ism manufacturing pmi": +1,
    "ism services pmi": +1,
    "consumer confidence": +1,
    "consumer sentiment": +1,
    "zew economic sentiment": +1,
    "ifo business climate": +1,
    "trade balance": +1,
}

_DIRECTION_ORDER = sorted(DIRECTION, key=len, reverse=True)


def direction_of(event_name: str) -> int:
    """+1, -1, or 0 when this release has no unambiguous reading."""
    name = (event_name or "").lower()
    for pat in _DIRECTION_ORDER:
        if pat in name:
            return DIRECTION[pat]
    return 0


def tradable(events: list[Event]) -> list[Event]:
    """Releases that could carry a directional view: timed, high-importance,
    with both a forecast and an actual, and a sign we are willing to state."""
    out = []
    for e in events:
        if not e.timed or e.importance != "high":
            continue
        if direction_of(e.event) == 0:
            continue
        if parse_value(e.actual) is None or parse_value(e.forecast) is None:
            continue
        out.append(e)
    return out


def coverage(events: list[Event]) -> dict:
    """What the cache actually holds — printed before any measurement so a thin
    calendar cannot be mistaken for a clean result."""
    if not events:
        return {"count": 0}
    timed = [e for e in events if e.timed]
    high = [e for e in events if e.importance == "high"]
    trad = tradable(events)
    return {
        "count": len(events),
        "first": min(e.ts for e in events).isoformat(),
        "last": max(e.ts for e in events).isoformat(),
        "high": len(high),
        "timed": len(timed),
        "tradable": len(trad),
        "currencies": sorted({e.currency for e in events}),
    }


__all__ = [
    "Event", "STORE_PATH", "fetch_month", "fetch_range", "save", "load",
    "server_to_utc", "utc_to_server", "server_dt",
    "currencies_for", "windows", "in_window",
    "parse_value", "direction_of", "tradable", "coverage", "DIRECTION",
]
