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
from collections import defaultdict

import MetaTrader5 as mt5

SYMBOLS = ["EURUSD", "GBPUSD", "USDCHF", "USDJPY"]
MAX_BARS = 65_000          # the terminal refuses more than this in one request
PERIODS = 3
SEED = 20261126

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


def s6(i, d, z_period=50, z_entry=2.0):
    win = d["c"][i - z_period + 1:i + 1]
    if len(win) < z_period:
        return None
    m = statistics.fmean(win)
    sd = math.sqrt(sum((x - m) ** 2 for x in win) / len(win))
    if sd <= 0:
        return None
    z = (d["c"][i] - m) / sd
    if z <= -z_entry:
        return "buy"
    if z >= z_entry:
        return "sell"
    return None


STRATEGIES = {
    "S1 как задумано":   (s1_intended, default_levels),
    "S1 как работал":    (s1_deployed, default_levels),
    "S2 Mean Reversion": (s2, default_levels),
    "S3 Range / Flat":   (s3, s3_levels),
    "S4 Breakout":       (s4, default_levels),
    "S4 как работал":    (s4_deployed, default_levels),
    "S5 Multi-Indicator": (s5, default_levels),
    "S6 Stat (z-score)": (s6, default_levels),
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
        out.append((r, abs(lv[1] - d["o"][i + 1]) / abs(d["o"][i + 1] - lv[0])))
        busy_until = i + held
    return out


def stats(rows):
    if not rows:
        return None
    rs = [r for r, _ in rows]
    n = len(rs)
    wins = sum(1 for r in rs if r > 0)
    exp = statistics.fmean(rs)
    sd = statistics.pstdev(rs) if n > 1 else 0.0
    se = sd / math.sqrt(n) if n else 0.0
    return {"n": n, "wr": wins / n, "exp": exp, "se": se, "total": sum(rs),
            "rr": statistics.fmean([q for _, q in rows])}


def line(label, st):
    if not st:
        return f"  {label:24} —  сделок нет"
    return (f"  {label:24} {st['n']:5}  точность {st['wr']:5.1%}  "
            f"ожидание {st['exp']:+6.3f}R ±{1.96 * st['se']:.3f}  "
            f"итого {st['total']:+8.1f}R  R:R {st['rr']:.2f}")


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
    d["ch_hi"], d["ch_lo"] = rolling_extremes(d["h"], d["l"], 30, skip=1)
    d["sq_hi"], d["sq_lo"] = rolling_extremes(d["h"], d["l"], 20, skip=2)
    # The window as it was deployed: it contained the breaking bar.
    d["sq_hi_old"], d["sq_lo_old"] = rolling_extremes(d["h"], d["l"], 20, skip=1)
    return d


def main(symbols, only, tf_name):
    if not mt5.initialize():
        print("mt5.initialize failed:", mt5.last_error())
        return 1
    tf = getattr(mt5, "TIMEFRAME_" + tf_name.upper(), None)
    if tf is None:
        print(f"неизвестный таймфрейм: {tf_name}")
        return 1

    random.seed(SEED)
    grand = defaultdict(list)
    cells = defaultdict(list)          # (strategy) -> list of per-cell totals

    for sym in symbols:
        rates = mt5.copy_rates_from_pos(sym, tf, 0, MAX_BARS)
        if rates is None or len(rates) < 5000:
            print(f"{sym}: недостаточно истории ({mt5.last_error()})")
            continue
        info = mt5.symbol_info(sym)
        cost = info.spread * info.point
        d = build(rates, info)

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
        print(f"\n═══ {sym} {tf_name.upper()} — {n} баров, "
              f"{t(0):%Y-%m-%d} .. {t(-1):%Y-%m-%d}, спред {info.spread} п. "
              f"= {drag:.3f}R за сделку ═══")

        for k in range(PERIODS):
            a, b = edges[k], edges[k + 1]
            print(f"\n период {k + 1}: {t(a):%Y-%m-%d} .. {t(b - 1):%Y-%m-%d}")
            for name, (rule, levels) in STRATEGIES.items():
                if only and only not in name:
                    continue
                sig = [(i, rule(i, d)) for i in range(a, b - 1)]
                sig = [(i, s) for i, s in sig if s]
                res = run(sig, d, levels, cost)

                # Control: same count, same geometry, random bars and sides.
                pool = list(range(a, b - 1))
                picks = random.sample(pool, min(len(sig), len(pool))) if sig else []
                ctl = run(sorted((i, random.choice(("buy", "sell"))) for i in picks),
                          d, levels, cost)

                grand[name] += res
                grand[name + " ~контроль"] += ctl
                st = stats(res)
                if st:
                    cells[name].append(st["total"])
                print(line(name, st))
                print(line("   ^ контроль", stats(ctl)))

    print("\n" + "═" * 78)
    print("ВСЁ ВМЕСТЕ — 4 пары x 3 периода")
    print("═" * 78)
    for name in STRATEGIES:
        if only and only not in name:
            continue
        st, ct = stats(grand[name]), stats(grand[name + " ~контроль"])
        print(line(name, st))
        print(line("   ^ контроль", ct))
        if st and ct:
            diff = st["exp"] - ct["exp"]
            se = math.sqrt(st["se"] ** 2 + ct["se"] ** 2)
            z = diff / se if se > 0 else 0.0
            pos = sum(1 for x in cells[name] if x > 0)
            print(f"  {'   ^ против контроля':24} {diff:+.3f}R  ({z:+.2f}σ)   "
                  f"прибыльных ячеек: {pos} из {len(cells[name])}")
        print()

    print("при цели ровно вдвое дальше стопа безубыточная точность — 33.3%")
    print("ячейка = одна пара в одном периоде; 12 ячеек всего")
    mt5.shutdown()
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--symbols", nargs="*", default=SYMBOLS)
    p.add_argument("--only", default="", help="подстрока имени стратегии")
    p.add_argument("--timeframe", default="H1",
                   help="M5, M15, M30, H1, H4, D1 — как на графике советника. "
                        "65000 баров это ~10.5 лет на H1, но только ~2 года "
                        "на M15, так что период проверки сильно короче")
    args = p.parse_args()
    sys.exit(main(args.symbols, args.only, args.timeframe))
