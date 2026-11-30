"""Measure WEF_S1..S6 on the terminal's own history.

Replicates the advisors, not the platform: entry rules from the .mq5 files,
levels from WEF_Common.mqh (2xATR stop, 4xATR target) except S3, which sets
its own. resolve_levels is deliberately NOT in the path — the platform's job
is to judge a signal, and putting it here would measure the platform.

WHAT THIS CANNOT TELL YOU
-------------------------
The indicators here are reimplementations. Where MetaTrader differs from the
textbook this follows MetaTrader, because that is what the advisors see:

  * RSI and ATR use Wilder smoothing, not a simple average
  * Bollinger bands use the POPULATION standard deviation (divide by N)
  * the MACD signal line is an SMA of the main line, not an EMA — this is a
    MetaTrader-specific choice and it is not configurable in the terminal

Get one of those wrong and the numbers below describe a strategy nobody is
running. They have not been checked against the terminal's own indicator
values; a survivor must be re-run in the Strategy Tester before it is
believed. Sockets are disabled in the tester, so such a run cannot touch the
database — which makes it safe as well as more faithful.

Entries are taken at the open of the bar after the signal. The live advisors
re-check every CheckInterval (300 s) and fill at the current bid/ask, so they
can enter mid-bar; bar-close entry is the conservative approximation.

S1 is run twice. Until 2026-11-26 the deployed code read its indicator
buffers oldest-first, so it compared the fast EMA of the previous bar against
the slow EMA of five bars earlier and computed the slope backwards. "as
deployed" is that rule; "as intended" is the one the comments describe.

Each strategy is measured against a control that fires at random bars, with a
random side, through the SAME level function — so the control inherits the
strategy's geometry and the only difference left is the entry rule.
"""
import argparse
import math
import random
import statistics
import sys
import time
import zlib
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple

import MetaTrader5 as mt5

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services import news_calendar as nc  # noqa: E402

SYMBOLS = ["EURUSD", "GBPUSD", "USDCHF", "USDJPY"]
MAX_BARS = 65_000          # the terminal refuses more than this in one request
PERIODS = 3
SEED = 20261126


# Filled by main() from the command line. Empty `events` means every calendar
# feature is simply absent, which is the right behaviour when no cache exists.
NEWS = {"events": [], "before": 30.0, "after": 60.0, "importance": "high",
        "start": None}      # first instant the calendar covers


def cell_rng(*parts) -> random.Random:
    """A generator that depends only on which cell this is.

    crc32 rather than hash(): Python randomises string hashing per process, so
    hash-seeded draws would differ between runs of the same command.
    """
    key = "|".join(str(p) for p in parts).encode("utf-8")
    return random.Random(SEED ^ zlib.crc32(key))

# WEF_Common.mqh
STOP_ATR_MULT, TARGET_ATR_MULT, ATR_PERIOD = 2.0, 4.0, 14


# ───────────────────────────── indicators ──────────────────────────────

def ema(v, period):
    k = 2.0 / (period + 1.0)
    out = [v[0]]
    for x in v[1:]:
        out.append(x * k + out[-1] * (1.0 - k))
    return out


def sma(v, period):
    out, run = [], 0.0
    for i, x in enumerate(v):
        run += x
        if i >= period:
            run -= v[i - period]
        out.append(run / min(i + 1, period))
    return out


def _wilder(series, period, seed_len=None):
    n = seed_len or period
    out = [sum(series[:n]) / n] * n
    for x in series[n:]:
        out.append((out[-1] * (period - 1) + x) / period)
    return out


def atr_wilder(h, l, c, period):
    trs = [h[0] - l[0]]
    for i in range(1, len(c)):
        trs.append(max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1])))
    return _wilder(trs, period)


def rsi_wilder(c, period):
    gains, losses = [0.0], [0.0]
    for i in range(1, len(c)):
        d = c[i] - c[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag, al = _wilder(gains, period), _wilder(losses, period)
    out = []
    for g, l in zip(ag, al):
        out.append(100.0 if l <= 0 else 100.0 - 100.0 / (1.0 + g / l))
    return out


def bollinger(c, period, dev):
    """MetaTrader divides the variance by N, not N-1."""
    mid = sma(c, period)
    up, lo = [], []
    for i in range(len(c)):
        a = max(0, i - period + 1)
        win = c[a:i + 1]
        m = mid[i]
        sd = math.sqrt(sum((x - m) ** 2 for x in win) / len(win))
        up.append(m + dev * sd)
        lo.append(m - dev * sd)
    return mid, up, lo


def macd(c, fast, slow, sig):
    f, s = ema(c, fast), ema(c, slow)
    main = [a - b for a, b in zip(f, s)]
    return main, sma(main, sig)        # SMA signal: MetaTrader's convention


def rolling_z(c, period):
    """Z-score of the close against its own trailing window.

    Running sums rather than a slice per bar: the per-bar version dominated
    the whole run once six timeframes were being swept.
    """
    out = [None] * len(c)
    s = s2_ = 0.0
    for i, x in enumerate(c):
        s += x
        s2_ += x * x
        if i >= period:
            old = c[i - period]
            s -= old
            s2_ -= old * old
        if i >= period - 1:
            m = s / period
            var = s2_ / period - m * m
            if var > 0:
                out[i] = (x - m) / math.sqrt(var)
    return out


def rolling_extremes(h, l, window, skip=1):
    """Highest high and lowest low over `window` bars ending at i-skip.

    `skip` mirrors the start shift of iHighest/iLowest. S3 reads the channel
    against the live price and uses skip=1. S4 compares the close of shift 1
    against the channel, so that bar must be outside it — skip=2.
    """
    hi, lo = [None] * len(h), [None] * len(l)
    for i in range(window + skip, len(h)):
        a, b = i - window - skip + 1, i - skip + 1
        hi[i] = max(h[a:b])
        lo[i] = min(l[a:b])
    return hi, lo


# ────────────────────────────── the calendar ───────────────────────────
#
# Two separate questions, deliberately kept apart:
#
#   1. Are the trades a rule opens around a scheduled release worse than the
#      ones it opens away from them? That is answered by PARTITIONING a rule's
#      own trades, not by re-running it filtered — the trades are the same
#      trades, so the comparison carries no extra multiple-comparison cost and
#      no new control is needed.
#   2. Can the release itself be traded? That is a rule like any other and gets
#      the same random control as S1..S6.

MIN_SURPRISE_HISTORY = 8        # prior releases needed before a z-score means anything


def attach_calendar(d, rates, symbol, events, before_min, after_min,
                    importance="high"):
    """Put UTC bar times, blackout windows and release surprises onto `d`.

    Bars are stamped in the broker's wall clock; the calendar is UTC. The
    conversion is DST-aware because MetaQuotes-Demo runs EET and a fixed +2
    would misplace every summer window by an hour.
    """
    d["utc"] = [nc.server_to_utc(int(r["time"])) for r in rates]
    d["black"] = nc.windows(events, symbol, before_min, after_min, importance)
    d["surprise"] = _surprise_sides(d, symbol, events)
    return d


_SURPRISE_CACHE = {}


def _surprise_z(events):
    """Signed, standardised surprise per release, using only earlier releases.

    A surprise is only large relative to how much this particular series
    usually misses by: 20K on payrolls is ordinary, 20K on a rate decision is
    inconceivable. The scale therefore comes from the same event's own history
    — and only from the part of it that had already happened, since a scale
    fitted over the whole sample would leak the future into every entry.
    """
    # The table depends only on the calendar, not on the symbol or timeframe,
    # and a sweep would otherwise rebuild it twenty-four times.
    key = id(events)
    if key in _SURPRISE_CACHE:
        return _SURPRISE_CACHE[key]

    by_series = defaultdict(list)
    for e in nc.tradable(events):
        by_series[(e.currency, e.event)].append(e)

    out = {}
    for (cur, _name), group in by_series.items():
        group.sort(key=lambda e: e.ts)
        seen = []
        for e in group:
            diff = nc.parse_value(e.actual) - nc.parse_value(e.forecast)
            if len(seen) >= MIN_SURPRISE_HISTORY:
                sd = statistics.pstdev(seen)
                if sd > 0:
                    z = (diff / sd) * nc.direction_of(e.event)
                    out.setdefault(e.epoch, []).append((cur, z))
            seen.append(diff)
    _SURPRISE_CACHE[key] = out
    return out


def _surprise_sides(d, symbol, events):
    """Per bar: the side implied by releases that landed during that bar.

    A release inside bar i can first be acted on at the open of bar i+1, which
    is where this harness enters anyway. Two releases in the same bar pulling
    opposite ways cancel — if EUR and USD both surprise upward, EURUSD has no
    directional case and the honest answer is no trade.
    """
    zmap = _surprise_z(events)
    if not zmap:
        return [0.0] * len(d["c"])

    base, quote = symbol[:3].upper(), symbol[3:6].upper()
    stamps = sorted(zmap)
    out = [0.0] * len(d["c"])
    utc = d["utc"]
    j = 0
    for i in range(len(utc) - 1):
        lo, hi = utc[i], utc[i + 1]
        while j < len(stamps) and stamps[j] < lo:
            j += 1
        k, net = j, 0.0
        while k < len(stamps) and stamps[k] < hi:
            for cur, z in zmap[stamps[k]]:
                # A stronger base currency lifts the pair; a stronger quote
                # currency pushes it down. Both can fire on the same bar.
                if cur == base:
                    net += z
                elif cur == quote:
                    net -= z
            k += 1
        out[i] = net
    return out


def news_surprise(i, d, min_z=1.0):
    """ID: the calendar. Trade the direction a surprise implies.

    This is the "we understand how the news will land" rule the project asked
    for, written as literally as it can honestly be written: only releases on
    `news_calendar.DIRECTION` are eligible, so the sign is stated in advance
    rather than fitted, and the size of the miss is measured against that
    series' own history.

    What it cannot model, and what makes every number it produces optimistic:
    entry is at the next bar's open, up to five minutes after the print on M5,
    whereas the real move is over in seconds and the spread widens several-fold
    across the release. A measured edge here is an upper bound on a live one.
    """
    z = d["surprise"][i]
    if z >= min_z:
        return "buy"
    if z <= -min_z:
        return "sell"
    return None


def news_surprise_strong(i, d):
    """The same rule, only for misses of two standard deviations or more."""
    return news_surprise(i, d, min_z=2.0)


def news_fade(i, d, min_z=1.0):
    """The opposite bet: the first move overshoots and comes back.

    Included because it costs one line and because it is the standard retort to
    the rule above. If both sides of the same coin score alike, neither is an
    edge — that symmetry is the cheapest test available here.
    """
    side = news_surprise(i, d, min_z)
    return None if side is None else ("sell" if side == "buy" else "buy")


# ───────────────────────────── strategies ──────────────────────────────
# Each returns a side, or None. `lv` returns (stop, target) for a side.

def default_levels(i, side, d):
    a = d["atr"][i]
    if a <= 0:
        return None
    px = d["o"][i + 1]
    if side == "buy":
        return px - STOP_ATR_MULT * a, px + TARGET_ATR_MULT * a
    return px + STOP_ATR_MULT * a, px - TARGET_ATR_MULT * a


def s1_intended(i, d, fast=12, slow=26, slope_bars=5):
    f, s, c = d["ema12"], d["ema26"], d["c"]
    if f[i] > s[i] and c[i] > f[i] and (s[i] - s[i - slope_bars]) > 0:
        return "buy"
    if f[i] < s[i] and c[i] < f[i] and (s[i] - s[i - slope_bars]) < 0:
        return "sell"
    return None


def s1_deployed(i, d, slope_bars=5):
    """The rule the oldest-first buffers actually produced."""
    f, s, c = d["ema12"], d["ema26"], d["c"]
    fv = f[i - 1]                 # fast[0] was the previous bar
    sv = s[i - slope_bars]        # slow[0] was slope_bars bars stale
    slope = s[i - slope_bars] - s[i]        # computed backwards
    if fv > sv and c[i] > fv and slope > 0:
        return "buy"
    if fv < sv and c[i] < fv and slope < 0:
        return "sell"
    return None


def s2(i, d, rsi_os=30.0, rsi_ob=70.0, flat_slope_atr=0.5):
    a = d["atr"][i]
    if a <= 0 or abs(d["ema50"][i] - d["ema50"][i - 10]) > flat_slope_atr * a:
        return None                                   # only fade a flat market
    px, r = d["c"][i], d["rsi"][i]
    if r <= rsi_os and px <= d["bb_lo"][i]:
        return "buy"
    if r >= rsi_ob and px >= d["bb_up"][i]:
        return "sell"
    return None


def s3(i, d, max_range_atr=6.0, edge_tol=0.15):
    a = d["atr"][i]
    top, bot = d["ch_hi"][i], d["ch_lo"][i]
    if a <= 0 or top is None:
        return None
    height = top - bot
    if height <= 0 or height > max_range_atr * a:
        return None                                   # a trend, not a channel
    px, band = d["c"][i], height * edge_tol
    if px <= bot + band:
        return "buy"
    if px >= top - band:
        return "sell"
    return None


def s3_levels(i, side, d):
    """Target the far edge, stop just outside the near one."""
    a = d["atr"][i]
    top, bot = d["ch_hi"][i], d["ch_lo"][i]
    if a <= 0 or top is None:
        return None
    if side == "buy":
        return bot - STOP_ATR_MULT * a * 0.5, top
    return top + STOP_ATR_MULT * a * 0.5, bot


def s4(i, d, squeeze_bars=20, max_squeeze_atr=4.0, vol_mult=1.5):
    a = d["atr"][i]
    top, bot = d["sq_hi"][i], d["sq_lo"][i]
    if a <= 0 or top is None:
        return None
    height = top - bot
    if height <= 0 or height > max_squeeze_atr * a:
        return None
    # vols[0] after the fix is shift 1; the average covers the 19 before it.
    window = d["v"][i - squeeze_bars:i]
    if len(window) < squeeze_bars:
        return None
    breaking, rest = window[-1], window[:-1]
    avg = sum(rest) / len(rest)
    if avg <= 0 or breaking < vol_mult * avg:
        return None
    close = d["c"][i - 1]                             # iClose(_Symbol,_Period,1)
    if close > top:
        return "buy"
    if close < bot:
        return "sell"
    return None


def s4_deployed(i, d, squeeze_bars=20, max_squeeze_atr=4.0, vol_mult=1.5):
    """S4 exactly as it shipped, with both defects.

    The channel included the breaking bar, so `close > top` could not be true;
    and the volume test read the oldest bar of the window rather than the
    newest. Expected output: nothing, ever.
    """
    a = d["atr"][i]
    top, bot = d["sq_hi_old"][i], d["sq_lo_old"][i]
    if a <= 0 or top is None:
        return None
    height = top - bot
    if height <= 0 or height > max_squeeze_atr * a:
        return None
    window = d["v"][i - squeeze_bars:i]
    if len(window) < squeeze_bars:
        return None
    breaking, rest = window[0], window[1:]            # the wrong bar
    avg = sum(rest) / len(rest)
    if avg <= 0 or breaking < vol_mult * avg:
        return None
    close = d["c"][i - 1]
    if close > top:
        return "buy"
    if close < bot:
        return "sell"
    return None


def s5(i, d, min_votes=3):
    bull = 0
    bull += 1 if d["ema12"][i] > d["ema26"][i] else 0
    bull += 1 if d["macd"][i] > d["macd_sig"][i] else 0
    bull += 1 if d["rsi"][i] > 50.0 else 0
    if bull >= min_votes:
        return "buy"
    if (3 - bull) >= min_votes:
        return "sell"
    return None


def s6(i, d, z_entry=2.0):
    z = d["z"][i]
    if z is None:
        return None
    if z <= -z_entry:
        return "buy"
    if z >= z_entry:
        return "sell"
    return None


# ──────────────── variants drawn from the evolution registry ────────────────
#
# The registry holds 364 components across 128 MQL5 articles, and almost every
# one of them appears exactly once: they are keyword tags lifted from titles
# and abstracts, not implementations and not evidence. They can say what is
# worth trying; they cannot say what works. Each variant below names the
# component it comes from, and is measured against the same random control as
# everything else, because a tag is a hypothesis.

def s1_slope_floor(i, d, slope_bars=5, min_slope_atr=0.10):
    """ID1 `least_squares_trendline` + `volatility_adaptive_indicator`.

    S1 accepts any slope above zero. The live log shows it entering on
    "наклон +0.00001 за 5 баров" — a number indistinguishable from flat,
    which is how a trend rule ends up trading noise. This fits the slow EMA
    by least squares over the window and requires the rise across it to be a
    real fraction of one ATR, so the threshold scales with volatility instead
    of being a constant somebody picked.
    """
    f, s, c, a = d["ema12"], d["ema26"], d["c"], d["atr"][i]
    if a <= 0:
        return None
    n = slope_bars + 1
    xs = range(n)
    ys = s[i - slope_bars:i + 1]
    mx = (n - 1) / 2.0
    my = sum(ys) / n
    den = sum((x - mx) ** 2 for x in xs)
    if den <= 0:
        return None
    beta = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / den
    rise = beta * slope_bars                      # total move across the window
    if abs(rise) < min_slope_atr * a:
        return None                               # flat in any meaningful sense
    if f[i] > s[i] and c[i] > f[i] and rise > 0:
        return "buy"
    if f[i] < s[i] and c[i] < f[i] and rise < 0:
        return "sell"
    return None


def s1_absolute_momentum(i, d, slope_bars=5, lookback=60, min_move_atr=1.0):
    """ID1, from `dual_momentum_signal` in top_strategies.py.

    Dual momentum refuses a long unless the asset is also rising on its own
    over a longer horizon. The published version compares against a benchmark
    and an annual risk-free rate, which does not transfer to intraday forex;
    the absolute-momentum half does. Requires the move over `lookback` bars
    to exceed one ATR in the direction being taken.
    """
    side = s1_intended(i, d, slope_bars=slope_bars)
    if side is None or i < lookback:
        return None
    a = d["atr"][i]
    if a <= 0:
        return None
    move = d["c"][i] - d["c"][i - lookback]
    if side == "buy" and move > min_move_atr * a:
        return "buy"
    if side == "sell" and -move > min_move_atr * a:
        return "sell"
    return None


def s2_session(i, d, quiet_from=21, quiet_to=7):
    """ID2 `session_decomposition`.

    Fading an extreme is a bet that nothing is driving it. London and New York
    are when something usually is. Restricts S2 to the quiet hours between the
    New York close and the London open, server time.
    """
    hour = d["hour"][i]
    inside = (hour >= quiet_from or hour < quiet_to)
    return s2(i, d) if inside else None


def s3_statistical_levels(i, d, max_range_atr=6.0, edge_tol=0.15):
    """ID3 `statistical_levels` — the only component the registry recorded twice.

    S3 builds its channel from the single highest high and lowest low of the
    window, so one spike defines both edges and the "channel" can be an
    artefact of one bar. This uses the 10th and 90th percentile of the closes
    instead: the same idea, measured where price actually spent its time.
    """
    a = d["atr"][i]
    if a <= 0 or i < 31:
        return None
    win = sorted(d["c"][i - 30:i])
    bot, top = win[len(win) // 10], win[-max(1, len(win) // 10)]
    height = top - bot
    if height <= 0 or height > max_range_atr * a:
        return None
    px, band = d["c"][i], height * edge_tol
    if px <= bot + band:
        return "buy"
    if px >= top - band:
        return "sell"
    return None


def s3_stat_levels(i, side, d):
    """Levels for the percentile channel: far edge as target, 1 ATR outside."""
    a = d["atr"][i]
    if a <= 0 or i < 31:
        return None
    win = sorted(d["c"][i - 30:i])
    bot, top = win[len(win) // 10], win[-max(1, len(win) // 10)]
    if side == "buy":
        return bot - STOP_ATR_MULT * a * 0.5, top
    return top + STOP_ATR_MULT * a * 0.5, bot


def s4_confirmed(i, d, squeeze_bars=20, max_squeeze_atr=4.0, vol_mult=1.5,
                 min_push_atr=0.25):
    """ID4 `breakout_confirmation`.

    Exceeding a level by one tick is not leaving a range. Requires the close
    to finish at least a quarter of an ATR beyond the edge.
    """
    side = s4(i, d, squeeze_bars, max_squeeze_atr, vol_mult)
    if side is None:
        return None
    a, close = d["atr"][i], d["c"][i - 1]
    if side == "buy" and close - d["sq_hi"][i] >= min_push_atr * a:
        return "buy"
    if side == "sell" and d["sq_lo"][i] - close >= min_push_atr * a:
        return "sell"
    return None


def s6_persistent(i, d, z_entry=2.0, hold=3):
    """ID6 `tail_dependency_model`.

    A z-score crossing its threshold on one bar is often a print, not a
    dislocation. Requires the deviation to have been there `hold` bars ago as
    well, at a lower threshold — persistence, not a spike.
    """
    z = d["z"][i]
    if z is None or i < hold or d["z"][i - hold] is None:
        return None
    prev = d["z"][i - hold]
    if z <= -z_entry and prev <= -z_entry * 0.5:
        return "buy"
    if z >= z_entry and prev >= z_entry * 0.5:
        return "sell"
    return None


STRATEGIES = {
    "S1 как задумано":    (s1_intended, default_levels),
    "S1 как работал":     (s1_deployed, default_levels),
    "S1 +порог наклона":  (s1_slope_floor, default_levels),
    "S1 +импульс":        (s1_absolute_momentum, default_levels),
    "S2 Mean Reversion":  (s2, default_levels),
    "S2 +сессия":         (s2_session, default_levels),
    "S3 Range / Flat":    (s3, s3_levels),
    "S3 +статуровни":     (s3_statistical_levels, s3_stat_levels),
    "S4 Breakout":        (s4, default_levels),
    "S4 +подтверждение":  (s4_confirmed, default_levels),
    "S5 Multi-Indicator": (s5, default_levels),
    "S6 Stat (z-score)":  (s6, default_levels),
    "S6 +устойчивость":   (s6_persistent, default_levels),
    "N1 по неожиданности": (news_surprise, default_levels),
    "N2 неожид. >=2σ":     (news_surprise_strong, default_levels),
    "N3 против новости":   (news_fade, default_levels),
}


# ────────────────────────────── execution ──────────────────────────────

def walk(side, i, d, stop, target, cost):
    """Open at bar i+1's open, exit at stop or target. Returns (R, bars held).

    When one bar contains both levels the stop is taken first: the path
    inside a bar is unknown and assuming the target would flatter the result.
    A bar that opens past a level fills at the open, which is how a stop
    actually behaves and the only way a loss exceeds 1R.
    """
    o, h, l = d["o"], d["h"], d["l"]
    entry = o[i + 1]
    risk = abs(entry - stop)
    if risk <= 0:
        return None
    # Both levels must be on the side of the entry that makes them levels.
    #
    # Strategies with absolute levels (S3 aims at the far edge of a channel)
    # fix them from bar i while the fill happens at bar i+1's open, so a gap
    # can open the position already past its own stop. The advisor computes
    # levels and entry from one price at one instant and cannot produce such
    # a setup; counting them here invented instant losses and pushed the
    # measured R:R to 16 against a geometric ceiling of 6.
    if side == "buy" and not (stop < entry < target):
        return None
    if side == "sell" and not (target < entry < stop):
        return None

    for j in range(i + 1, len(o)):
        if side == "buy":
            if o[j] <= stop:
                return (o[j] - entry - cost) / risk, j - i
            if l[j] <= stop:
                return (stop - entry - cost) / risk, j - i
            if h[j] >= target:
                return (target - entry - cost) / risk, j - i
        else:
            if o[j] >= stop:
                return (entry - o[j] - cost) / risk, j - i
            if h[j] >= stop:
                return (entry - stop - cost) / risk, j - i
            if l[j] <= target:
                return (entry - target - cost) / risk, j - i
    return None                                       # still open at the end


def run(entries, d, levels, cost):
    """One position at a time, exactly as WefHasPosition enforces."""
    out, busy_until = [], -1
    for i, side in entries:
        if i <= busy_until or i + 1 >= len(d["o"]):
            continue
        lv = levels(i, side, d)
        if lv is None:
            continue
        # A stop inside the noise is not a stop. signal_levels refuses any
        # source whose stop is under one ATR, for the measured reason that
        # such trades close at a loss within hours; the same floor applies
        # here. Without it a bar that opens between a channel edge and its
        # stop leaves a risk of a few points and an R:R in the dozens —
        # arithmetic, not a trade.
        if abs(d["o"][i + 1] - lv[0]) < 0.5 * d["atr"][i]:
            continue
        got = walk(side, i, d, lv[0], lv[1], cost)
        if got is None:
            continue
        r, held = got
        rr = abs(lv[1] - d["o"][i + 1]) / abs(d["o"][i + 1] - lv[0])
        # Entry and exit bars travel with the trade so a result can be sliced
        # by what the calendar was doing, without re-running anything.
        out.append(Trade(r=r, rr=rr, enter=i + 1, exit=i + held,
                         hour=int(d["utc"][i + 1] // 3600) % 24))
        busy_until = i + held
    return out


class Trade(NamedTuple):
    r: float
    rr: float
    enter: int            # bar the position was opened on
    exit: int             # bar it closed on
    hour: int             # UTC hour of the entry — carried because buckets are
                          # pooled across symbols, each with its own bar array


def stats(rows):
    if not rows:
        return None
    rs = [t.r for t in rows]
    n = len(rs)
    wins = sum(1 for r in rs if r > 0)
    exp = statistics.fmean(rs)
    sd = statistics.pstdev(rs) if n > 1 else 0.0
    se = sd / math.sqrt(n) if n else 0.0
    return {"n": n, "wr": wins / n, "exp": exp, "se": se, "total": sum(rs),
            "rr": statistics.fmean([t.rr for t in rows])}


def line(label, st):
    if not st:
        return f"  {label:24} —  сделок нет"
    return (f"  {label:24} {st['n']:5}  точность {st['wr']:5.1%}  "
            f"ожидание {st['exp']:+6.3f}R ±{1.96 * st['se']:.3f}  "
            f"итого {st['total']:+8.1f}R  R:R {st['rr']:.2f}")


def split_by_news(trades, d):
    """Partition a rule's trades by what the calendar was doing.

    Three buckets, because "don't trade in the noise" can mean two different
    rules and they are worth separating:

      opened_in   the position was opened inside a release window — the thing
                  an entry filter would have prevented
      held_over   it was opened in the clear but a release landed before it
                  closed — only a flat-before-news rule would prevent that.
                  DO NOT read this bucket as a news effect. Spanning a release
                  requires surviving long enough to reach one, so it selects
                  trades that did not hit their near stop early, and with a
                  target twice as far as the stop those survivors reach it
                  disproportionately often. It comes out strongly positive for
                  every single rule (S1 on M5: +0.268R over 887 trades against
                  -0.157R for the clear ones) and that is survivorship, not
                  news. It is reported because leaving it out would move those
                  trades into one of the other two buckets and confound those
                  instead.
      clear       neither

    `d["black"]` is already merged, so a position spanning two releases is
    counted once.

    Trades from before the calendar begins are dropped rather than counted as
    clear. The cache starts in 2015 while H4 history reaches 2002 and D1 1992,
    so keeping them would stuff the "clear" bucket with a decade of trades
    whose only distinction is that nobody recorded the news that week — and
    the filter would look useless by construction.
    """
    black = d.get("black") or []
    utc = d["utc"]
    floor = NEWS["start"]
    opened_in, held_over, clear = [], [], []
    for t in trades:
        if t.enter >= len(utc):
            continue
        if floor is not None and utc[t.enter] < floor:
            continue
        if nc.in_window(utc[t.enter], black):
            opened_in.append(t)
            continue
        end = utc[min(t.exit, len(utc) - 1)]
        if _window_between(utc[t.enter], end, black):
            held_over.append(t)
        else:
            clear.append(t)
    return opened_in, held_over, clear


def news_verdict(opened_in, held_over, clear):
    """Is a trade opened in a release window measurably worse than one that
    is not? Returns the gap and how many standard errors it is.

    Two gaps, because the raw one is confounded and the confound is large.

    Releases happen at fixed hours — US prints at 12:30/13:30 UTC, euro-zone
    ones around 09:00 — so "entered inside a window" is very nearly "entered
    during London or New York", and "clear" is very nearly "entered overnight
    or during Asia". On H4, where a bar opens every four hours, the partition
    is almost purely that. The first run of this comparison put 66 of 83 cells
    on the side of "the window is BETTER", strengthening steadily from -0.1R
    on M5 to -0.86R on H4 — a gradient far too orderly to be news, and exactly
    what a session effect looks like.

    `gap_hour` therefore compares in-window trades only against clear trades
    taken in the SAME hour of the day, and averages those per-hour gaps
    weighted by how many in-window trades each hour holds. Whatever is left
    after that is attributable to the release rather than to the clock.
    """
    a, b = stats(opened_in), stats(clear)
    out = {"in": a, "held": stats(held_over), "clear": b,
           "gap": None, "sigma": None, "gap_hour": None, "n_hours": 0}
    if not a or not b:
        return out
    gap = b["exp"] - a["exp"]            # positive => the window hurts
    se = math.sqrt(a["se"] ** 2 + b["se"] ** 2)
    out["gap"] = gap
    out["sigma"] = gap / se if se > 0 else 0.0
    out.update(_hour_matched_gap(opened_in, clear))
    return out


def _hour_matched_gap(opened_in, clear):
    """The same gap, computed hour by hour and recombined.

    An hour with no clear trades to compare against contributes nothing rather
    than being filled in from the pooled average, which would smuggle the
    session effect back in through the gaps.
    """
    def by_hour(trades):
        out = defaultdict(list)
        for t in trades:
            out[t.hour].append(t.r)
        return out

    ins, cls = by_hour(opened_in), by_hour(clear)
    num = den = 0.0
    hours = 0
    for h, rs in ins.items():
        other = cls.get(h)
        if not other:
            continue
        gap = statistics.fmean(other) - statistics.fmean(rs)
        num += gap * len(rs)
        den += len(rs)
        hours += 1
    if den <= 0:
        return {"gap_hour": None, "n_hours": 0}
    return {"gap_hour": num / den, "n_hours": hours}


def _window_between(a, b, merged):
    """Does any merged window overlap the open interval (a, b]?"""
    lo, hi = 0, len(merged)
    while lo < hi:                       # first window whose end is past `a`
        mid = (lo + hi) // 2
        if merged[mid][1] < a:
            lo = mid + 1
        else:
            hi = mid
    return lo < len(merged) and merged[lo][0] <= b


# ──────────────────────────────── main ─────────────────────────────────

def build(rates, info):
    c = [float(r["close"]) for r in rates]
    d = {
        "o": [float(r["open"]) for r in rates],
        "h": [float(r["high"]) for r in rates],
        "l": [float(r["low"]) for r in rates],
        "c": c,
        "v": [float(r["tick_volume"]) for r in rates],
    }
    d["atr"] = atr_wilder(d["h"], d["l"], c, ATR_PERIOD)
    d["ema12"], d["ema26"], d["ema50"] = ema(c, 12), ema(c, 26), ema(c, 50)
    d["rsi"] = rsi_wilder(c, 14)
    _, d["bb_up"], d["bb_lo"] = bollinger(c, 20, 2.0)
    d["macd"], d["macd_sig"] = macd(c, 12, 26, 9)
    d["hour"] = [(int(r["time"]) // 3600) % 24 for r in rates]
    d["z"] = rolling_z(c, 50)
    d["ch_hi"], d["ch_lo"] = rolling_extremes(d["h"], d["l"], 30, skip=1)
    d["sq_hi"], d["sq_lo"] = rolling_extremes(d["h"], d["l"], 20, skip=2)
    # The window as it was deployed: it contained the breaking bar.
    d["sq_hi_old"], d["sq_lo_old"] = rolling_extremes(d["h"], d["l"], 20, skip=1)
    # Calendar-free defaults, so a run without a cache produces "no trades" for
    # the news rules rather than a KeyError halfway through a sweep.
    d["utc"] = [float(r["time"]) for r in rates]
    d["black"] = []
    d["surprise"] = [0.0] * len(c)
    return d


def fetch(sym, tf, tries=4):
    """Bars for a symbol, retrying while the terminal fetches them.

    The terminal downloads history lazily, per symbol and per timeframe. The
    first request for a timeframe nobody has opened returns NOTHING while the
    download runs — not fewer bars, nothing — and the sweep read that as "no
    history" and skipped H4 and D1 entirely. Asked again a moment later the
    same call returned 50617 H4 bars and 14416 D1.

    So retry the same size rather than stepping down: the limit here is what
    the broker holds, and copy_rates_from_pos already returns that happily
    when asked for more.
    """
    for attempt in range(tries):
        rates = mt5.copy_rates_from_pos(sym, tf, 0, MAX_BARS)
        if rates is not None and len(rates) >= 1500:
            return rates
        if attempt + 1 < tries:
            time.sleep(2.0)            # give the download a moment
    return None


def drop_synthetic_prefix(rates):
    """Cut the reconstructed history the broker glues onto the front.

    EURUSD D1 comes back with 14416 bars starting 1971-01-04 — 28 years
    before the euro existed. Those bars carry open == high == low == close
    and tick_volume == 1: one reconstructed closing price each, carried over
    from whatever predecessor rate was used, not a bar anyone could trade.
    7161 of the 14416 are like that. Half the daily sample is fabricated, and
    the same block appears on H4 at daily spacing.

    A zero-range bar cannot touch a stop or a target inside itself, and its
    true range is only the gap from the previous close, so ATR collapses and
    the geometry stops meaning anything. Over that stretch a trend rule can
    hardly lose — there is no intrabar noise to stop it out. Every "passes"
    verdict in the first sweep came from D1 and H4, which is precisely where
    the contamination sits.

    One tick in a bar is the criterion, not a flat range: a real holiday bar
    can be flat, and judging by range left 589 fabricated bars behind and a
    start date of 1973. Cutting at the last tick_volume <= 1 leaves zero flat
    bars and zero single-tick bars on all four pairs. Real history then
    starts 2007 for EURUSD, 1992 for USDJPY, 2009 for USDCHF; GBPUSD has no
    synthetic block at all.
    """
    last = -1
    for i, r in enumerate(rates):
        if r["tick_volume"] <= 1:
            last = i
    # A single-tick bar in the recent tail is a quiet session, not fiction;
    # refusing to cut there keeps a dead weekend from deleting the sample.
    if last < 0 or last > len(rates) * 0.9:
        return rates, 0
    return rates[last + 1:], last + 1


def measure(symbols, only, tf_name, verbose=True):
    tf = getattr(mt5, "TIMEFRAME_" + tf_name.upper(), None)
    if tf is None:
        print(f"неизвестный таймфрейм: {tf_name}")
        return None

    grand = defaultdict(list)
    cells = defaultdict(list)          # (strategy) -> list of per-cell totals
    news_split = defaultdict(lambda: ([], [], []))   # opened_in / held_over / clear
    drags, spans = [], []

    for sym in symbols:
        rates = fetch(sym, tf)
        if rates is not None:
            rates, cut = drop_synthetic_prefix(rates)
            if cut and verbose:
                print(f"{sym} {tf_name}: отброшено {cut} восстановленных баров "
                      f"(O=H=L=C) в начале серии")
        # 65000 bars is ~10.5 years on H1 but only ~2.6 on M15, and on H4 and
        # above the broker simply has less history than the cap. 1500 keeps
        # the daily series usable while still refusing a stub.
        if rates is None or len(rates) < 1500:
            print(f"{sym} {tf_name}: недостаточно истории "
                  f"({0 if rates is None else len(rates)} баров)")
            continue
        info = mt5.symbol_info(sym)
        cost = info.spread * info.point
        d = build(rates, info)
        if NEWS["events"]:
            attach_calendar(d, rates, sym, NEWS["events"],
                            NEWS["before"], NEWS["after"], NEWS["importance"])

        import datetime as dt
        t = lambda k: dt.datetime.fromtimestamp(int(rates[k]["time"]), dt.timezone.utc)
        n = len(d["c"])
        start = 120                     # past every warm-up above
        edges = [start + (n - start) * k // PERIODS for k in range(PERIODS + 1)]

        # The spread is a fixed cost per trade while the stop scales with ATR,
        # so a lower timeframe pays the same spread against a smaller risk.
        # Report the ratio: it is the hurdle any edge has to clear.
        atr_mid = statistics.fmean(d["atr"][start:])
        drag = cost / (STOP_ATR_MULT * atr_mid) if atr_mid > 0 else 0.0
        drags.append(drag)
        spans.append((t(0), t(-1)))
        if verbose:
            print(f"\n═══ {sym} {tf_name.upper()} — {n} баров, "
                  f"{t(0):%Y-%m-%d} .. {t(-1):%Y-%m-%d}, спред {info.spread} п. "
                  f"= {drag:.3f}R за сделку ═══")

        for k in range(PERIODS):
            a, b = edges[k], edges[k + 1]
            if verbose:
                print(f"\n период {k + 1}: {t(a):%Y-%m-%d} .. {t(b - 1):%Y-%m-%d}")
            for name, (rule, levels) in STRATEGIES.items():
                if only and only not in name:
                    continue
                sig = [(i, rule(i, d)) for i in range(a, b - 1)]
                sig = [(i, s) for i, s in sig if s]
                res = run(sig, d, levels, cost)

                # Control: same count, same geometry, random bars and sides.
                #
                # The draws come from an RNG seeded per cell rather than from
                # one shared stream. With a shared stream the control depended
                # on how many strategies were in the run, so the same rule on
                # the same bars scored +3.37σ inside a full sweep and +5.54σ
                # when run alone — the strategy's own trades were identical and
                # only its yardstick had moved. Per-cell seeding makes a cell
                # reproducible on its own.
                rng = cell_rng(name, sym, tf_name, k)
                pool = list(range(a, b - 1))
                picks = rng.sample(pool, min(len(sig), len(pool))) if sig else []
                ctl = run(sorted((i, rng.choice(("buy", "sell"))) for i in picks),
                          d, levels, cost)

                grand[name] += res
                grand[name + " ~контроль"] += ctl
                if NEWS["events"]:
                    o_in, held, clr = split_by_news(res, d)
                    buckets = news_split[name]
                    buckets[0].extend(o_in)
                    buckets[1].extend(held)
                    buckets[2].extend(clr)
                st = stats(res)
                if st:
                    cells[name].append(st["total"])
                if verbose:
                    print(line(name, st))
                    print(line("   ^ контроль", stats(ctl)))

    out = {}
    for name in STRATEGIES:
        if only and only not in name:
            continue
        st, ct = stats(grand[name]), stats(grand[name + " ~контроль"])
        edge = sigma = None
        if st and ct:
            edge = st["exp"] - ct["exp"]
            se = math.sqrt(st["se"] ** 2 + ct["se"] ** 2)
            sigma = edge / se if se > 0 else 0.0
        o_in, held, clr = news_split[name]
        out[name] = {"st": st, "ct": ct, "edge": edge, "sigma": sigma,
                     "pos": sum(1 for x in cells[name] if x > 0),
                     "n_cells": len(cells[name]),
                     "news": news_verdict(o_in, held, clr)}

    if verbose:
        print("\n" + "═" * 78)
        print(f"ВСЁ ВМЕСТЕ — {tf_name.upper()}, {len(spans)} пар x {PERIODS} периода")
        print("═" * 78)
        for name, r in out.items():
            print(line(name, r["st"]))
            print(line("   ^ контроль", r["ct"]))
            if r["edge"] is not None:
                print(f"  {'   ^ против контроля':24} {r['edge']:+.3f}R  "
                      f"({r['sigma']:+.2f}σ)   прибыльных ячеек: "
                      f"{r['pos']} из {r['n_cells']}")
            print()
        print("при цели ровно вдвое дальше стопа безубыточная точность — 33.3%")

        if NEWS["events"]:
            print("\n" + "═" * 78)
            print(f"ФИЛЬТР НОВОСТЕЙ — окно -{NEWS['before']:g}/+{NEWS['after']:g} мин "
                  f"вокруг релизов важности «{NEWS['importance']}»")
            print("═" * 78)
            import datetime as _dt
            cal0 = _dt.datetime.fromtimestamp(NEWS["start"], _dt.timezone.utc)
            print(f"  только сделки с {cal0:%Y-%m-%d} — раньше календаря нет, и "
                  f"считать те сделки 'вне окон' значило бы")
            print("  записать в заслугу фильтру десять лет, про которые просто "
                  "ничего не известно")
            print("  положительный разрыв = сделки В ОКНЕ хуже, то есть фильтр помогает\n")
            for name, r in out.items():
                nv = r["news"]
                if not nv or nv["gap"] is None:
                    print(f"  {name:24} — не с чем сравнивать")
                    continue
                print(f"  {name}")
                print(line("   в окне релиза", nv["in"]))
                print(line("   держалась через", nv["held"]))
                print(line("   вне окон", nv["clear"]))
                print(f"  {'   ^ разрыв':24} {nv['gap']:+.3f}R  "
                      f"({nv['sigma']:+.2f}σ)")
                if nv.get("gap_hour") is not None:
                    print(f"  {'   ^ в том же часе':24} {nv['gap_hour']:+.3f}R  "
                          f"(сопоставлено часов: {nv['n_hours']})")
                print()

    return {"rows": out,
            "drag": statistics.fmean(drags) if drags else 0.0,
            "span": (min(s[0] for s in spans), max(s[1] for s in spans))
                    if spans else None}


def sweep(symbols, only, timeframes):
    """Which timeframe suits each strategy — judged against its own control.

    Raw expectancy cannot answer this: the spread is a fixed cost against a
    stop that shrinks with the timeframe, so the lowest timeframe always
    looks worst and the highest always looks best, whatever the rule does.
    The comparison that means something is the gap to a random entry measured
    on the SAME bars with the SAME geometry, which carries that cost too.

    Read the matrix knowing how many numbers are in it. Thirteen rules across
    six timeframes is 78 cells; under the null the largest is about +2.5
    sigma by construction. A timeframe is only "better" for a rule if the gap
    is large AND the rule is profitable in most of its twelve pair-period
    cells there.
    """
    results = {}
    for tf in timeframes:
        print(f"\n{'#' * 78}\n# {tf}\n{'#' * 78}")
        r = measure(symbols, only, tf, verbose=False)
        if not r or not r["span"]:
            print(f"  {tf}: истории нет ни по одной паре — таймфрейм пропущен")
            continue
        results[tf] = r
        span = r["span"]
        print(f"  история {span[0]:%Y-%m-%d} .. {span[1]:%Y-%m-%d}, "
              f"спред в среднем {r['drag']:.3f}R за сделку")

    names = [n for n in STRATEGIES if not only or only in n]
    print("\n" + "═" * 78)
    print("ПРЕИМУЩЕСТВО НАД СЛУЧАЙНЫМ ВХОДОМ, σ  (в скобках — прибыльных ячеек из 12)")
    print("═" * 78)
    head = "  " + "стратегия".ljust(22) + "".join(f"{tf:>13}" for tf in results)
    print(head)
    print("  " + "-" * (len(head) - 2))
    for n in names:
        row = "  " + n.ljust(22)
        for tf in results:
            r = results[tf]["rows"].get(n)
            if not r or r["sigma"] is None:
                row += f"{'—':>13}"
            else:
                row += f"{r['sigma']:+6.2f} ({r['pos']:2}){'':1}"
        print(row)

    print("\n" + "═" * 78)
    print("ЛУЧШИЙ ТАЙМФРЕЙМ ПО КАЖДОЙ СТРАТЕГИИ")
    print("═" * 78)
    for n in names:
        have = [(tf, results[tf]["rows"][n]) for tf in results
                if results[tf]["rows"].get(n) and results[tf]["rows"][n]["sigma"] is not None]
        if not have:
            print(f"  {n:22} — нет сделок ни на одном таймфрейме")
            continue
        tf, r = max(have, key=lambda kv: kv[1]["sigma"])
        verdict = ("годится" if r["sigma"] >= 2.5 and r["pos"] >= 8
                   else "в пределах шума")
        print(f"  {n:22} {tf:>4}  {r['sigma']:+5.2f}σ  "
              f"ожидание {r['st']['exp']:+.3f}R  "
              f"ячеек {r['pos']}/{r['n_cells']}  — {verdict}")
    print("\nпорог 'годится' назначен ДО прогона: +2.5σ и не меньше 8 ячеек из 12.")
    print(f"{len(names) * len(results)} клеток в таблице; под нулевой гипотезой "
          f"максимум сам по себе даёт около +2.5σ, поэтому одного σ недостаточно.")

    if NEWS["events"]:
        news_table(names, results)
    return 0


def news_table(names, results):
    """Does trading through a release cost anything, measured per timeframe.

    This is the question the filter exists to answer, and it is answered by
    the same trades either way — a rule's own entries split by whether the
    calendar was busy. No second control, no re-run, so the only thing that
    differs between the two columns is the news.
    """
    print("\n" + "═" * 78)
    print("СДЕЛКИ В НОВОСТНОМ ОКНЕ ПРОТИВ ОСТАЛЬНЫХ, разрыв в R  "
          "(+ значит фильтр помогает)")
    print("═" * 78)
    head = "  " + "стратегия".ljust(22) + "".join(f"{tf:>13}" for tf in results)
    print(head)
    print("  " + "-" * (len(head) - 2))

    raw, hourly, w_raw, w_hour, total = [], [], 0.0, 0.0, 0
    for n in names:
        row = "  " + n.ljust(22)
        for tf in results:
            r = results[tf]["rows"].get(n)
            nv = (r or {}).get("news")
            if not nv or nv["gap"] is None:
                row += f"{'—':>13}"
                continue
            gh = nv.get("gap_hour")
            cell = f"{nv['gap']:+.2f}/{gh:+.2f}" if gh is not None \
                else f"{nv['gap']:+.2f}/   —"
            row += f"{cell:>13}"
            raw.append(nv["gap"])
            w_raw += nv["gap"] * nv["in"]["n"]
            total += nv["in"]["n"]
            if gh is not None:
                hourly.append(gh)
                w_hour += gh * nv["in"]["n"]
        print(row)

    print("\n  в каждой клетке: сырой разрыв / с поправкой на час суток\n")
    if not raw:
        print("  ни одна стратегия не открыла сделок внутри окон — "
              "сравнивать нечего")
        return
    print(f"  сырой:         клеток в пользу фильтра "
          f"{sum(1 for g in raw if g > 0)} из {len(raw)},  "
          f"взвешенный разрыв {w_raw / total:+.3f}R")
    if hourly:
        print(f"  с поправкой:   клеток в пользу фильтра "
              f"{sum(1 for g in hourly if g > 0)} из {len(hourly)},  "
              f"взвешенный разрыв {w_hour / total:+.3f}R")
    print(f"  всего сделок в окнах: {total}")
    print("\n  Сырая цифра спутана со временем суток: релизы выходят в "
          "фиксированные часы,\n  поэтому 'в окне' почти совпадает с 'в лондонскую "
          "или нью-йоркскую сессию', а\n  'вне окон' — с азиатской и ночью. "
          "Сравнение внутри одного часа убирает это.")


def load_news(before, after, importance):
    """Put the calendar into NEWS, and say plainly what was found.

    Silence here would be the worst outcome: a sweep that quietly measured no
    news effect because the cache was missing looks exactly like a sweep that
    measured no news effect because there is none.
    """
    events = nc.load()
    if not events:
        print(f"Календарь не найден ({nc.STORE_PATH}). Новостные правила и "
              f"разбиение по окнам пропущены.")
        print("Скачать:  py -3.13 scripts/news_fetch.py --from 2015-01")
        return
    NEWS.update(events=events, before=float(before), after=float(after),
                importance=importance,
                start=min(e.epoch for e in events))
    cov = nc.coverage(events)
    print(f"Календарь: {cov['count']} событий, {cov['first'][:10]} .. "
          f"{cov['last'][:10]}; важных {cov['high']}, "
          f"с направлением {cov['tradable']}")
    print(f"Окно блэкаута: -{float(before):g} / +{float(after):g} мин "
          f"вокруг релизов важности «{importance}»")


def main(symbols, only, tf_name, do_sweep, timeframes,
         before, after, importance, no_news):
    if not no_news:
        load_news(before, after, importance)
    if not mt5.initialize():
        print("mt5.initialize failed:", mt5.last_error())
        return 1
    rc = sweep(symbols, only, timeframes) if do_sweep \
        else (0 if measure(symbols, only, tf_name) else 1)
    mt5.shutdown()
    return rc


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--symbols", nargs="*", default=SYMBOLS)
    p.add_argument("--only", default="", help="подстрока имени стратегии")
    p.add_argument("--timeframe", default="H1",
                   help="M5, M15, M30, H1, H4, D1 — как на графике советника. "
                        "65000 баров это ~10.5 лет на H1, но только ~2 года "
                        "на M15, так что период проверки сильно короче")
    p.add_argument("--sweep", action="store_true",
                   help="пройти по всем таймфреймам и сказать, какой каждой "
                        "стратегии подходит лучше")
    p.add_argument("--timeframes", nargs="*",
                   default=["M5", "M15", "M30", "H1", "H4", "D1"])
    p.add_argument("--news-before", default=30.0, type=float,
                   help="минут до релиза, с которых начинается окно (30)")
    p.add_argument("--news-after", default=60.0, type=float,
                   help="минут после релиза, которыми окно кончается (60)")
    p.add_argument("--news-importance", default="high",
                   choices=["high", "medium"],
                   help="'high' — только важнейшие релизы; 'medium' добавляет "
                        "средние и расширяет блэкаут в несколько раз")
    p.add_argument("--no-news", action="store_true",
                   help="не загружать календарь вовсе")
    args = p.parse_args()
    sys.exit(main(args.symbols, args.only, args.timeframe,
                  args.sweep, args.timeframes,
                  args.news_before, args.news_after, args.news_importance,
                  args.no_news))
