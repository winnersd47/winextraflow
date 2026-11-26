"""Measure WEF_S1_TrendFollowing on the terminal's own history.

Replicates the advisor, not the platform: entry rule from
WEF_S1_TrendFollowing.mq5, levels from WEF_Common.mqh (2xATR stop, 4xATR
target). resolve_levels is deliberately NOT in the path — it rewrites forex
levels into R:R 0.23 and would measure the platform instead of the strategy.

Because the target sits at exactly twice the stop distance, a clean win is
+2R and a clean loss is -1R, so break-even win rate is 33.3%. Gaps are
honoured: if a bar opens past a level, the fill is the open, which is how a
stop actually behaves and is the only way a loss can exceed 1R.

Reported per pair AND per period. A rule that only works in one third of
the history is a rule fitted to that third — the advisors have already
produced three periods with three different winners and an empty
intersection, so a single aggregate number would be worthless here.

Two controls run beside it:
  * random entries, same geometry, same count — a 2:1 target on a random
    walk pays 33.3% by construction, so this is what "no edge" looks like
  * always-long entries, same geometry — catches a rule that merely
    inherits a directional drift in the sample
"""
import random
import statistics
import sys

import MetaTrader5 as mt5

SYMBOLS = ["EURUSD", "GBPUSD", "USDCHF", "USDJPY"]
FAST, SLOW, SLOPE_BARS, ATR_PERIOD = 12, 26, 5, 14
STOP_MULT, TARGET_MULT = 2.0, 4.0
PERIODS = 3
MAX_BARS = 65_000          # the terminal refuses more than this in one request
SEED = 20261125


def ema(values, period):
    k = 2.0 / (period + 1.0)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1.0 - k))
    return out


def atr_wilder(high, low, close, period):
    """Wilder smoothing, as MQL5's iATR uses."""
    trs = [high[0] - low[0]]
    for i in range(1, len(close)):
        trs.append(max(high[i] - low[i],
                       abs(high[i] - close[i - 1]),
                       abs(low[i] - close[i - 1])))
    out = [sum(trs[:period]) / period] * period
    for i in range(period, len(trs)):
        out.append((out[-1] * (period - 1) + trs[i]) / period)
    return out


def entry_side(i, f, s, close):
    if f[i] > s[i] and close[i] > f[i] and (s[i] - s[i - SLOPE_BARS]) > 0.0:
        return "buy"
    if f[i] < s[i] and close[i] < f[i] and (s[i] - s[i - SLOPE_BARS]) < 0.0:
        return "sell"
    return None


def walk(side, i, o, h, l, atr_at_entry, cost):
    """Open at bar i+1's open, exit at stop or target. Returns R, bars held.

    When a single bar contains both levels the stop is taken first: the bar's
    internal path is unknown and assuming the target would flatter the result.
    """
    entry = o[i + 1]
    risk = STOP_MULT * atr_at_entry
    if risk <= 0:
        return None
    if side == "buy":
        stop, target = entry - risk, entry + TARGET_MULT * atr_at_entry
    else:
        stop, target = entry + risk, entry - TARGET_MULT * atr_at_entry

    for j in range(i + 1, len(o)):
        if side == "buy":
            if o[j] <= stop:                       # gapped through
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
    return None                                    # still open at the end


def run(entries, o, h, l, atr, cost):
    """One position at a time, exactly as WefHasPosition enforces."""
    results, busy_until = [], -1
    for i, side in entries:
        if i <= busy_until or i + 1 >= len(o):
            continue
        out = walk(side, i, o, h, l, atr[i], cost)
        if out is None:
            continue
        r, held = out
        results.append(r)
        busy_until = i + held
    return results


def report(label, rs):
    if not rs:
        print(f"  {label:22} —  сделок нет")
        return
    wins = sum(1 for r in rs if r > 0)
    wr = wins / len(rs)
    exp = statistics.fmean(rs)
    print(f"  {label:22} {len(rs):5} сделок  точность {wr:5.1%}  "
          f"ожидание {exp:+6.3f}R  итого {sum(rs):+8.1f}R")


if not mt5.initialize():
    print("mt5.initialize failed:", mt5.last_error())
    sys.exit(1)

random.seed(SEED)
grand = {"s1": [], "random": [], "long": []}

for sym in SYMBOLS:
    rates = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_H1, 0, MAX_BARS)
    if rates is None or len(rates) < 5000:
        print(f"{sym}: недостаточно истории ({mt5.last_error()})")
        continue

    o = [float(r["open"]) for r in rates]
    h = [float(r["high"]) for r in rates]
    l = [float(r["low"]) for r in rates]
    c = [float(r["close"]) for r in rates]
    import datetime as _dt
    t0 = _dt.datetime.fromtimestamp(int(rates[0]["time"]), _dt.timezone.utc)
    t1 = _dt.datetime.fromtimestamp(int(rates[-1]["time"]), _dt.timezone.utc)

    info = mt5.symbol_info(sym)
    cost = info.spread * info.point          # one round trip, current spread

    f, s, atr = ema(c, FAST), ema(c, SLOW), atr_wilder(h, l, c, ATR_PERIOD)
    start = max(SLOW, ATR_PERIOD, SLOPE_BARS) + 5
    n = len(c)
    edges = [start + (n - start) * k // PERIODS for k in range(PERIODS + 1)]

    print(f"\n=== {sym} H1 — {len(c)} баров, "
          f"{t0:%Y-%m-%d} .. {t1:%Y-%m-%d}, спред {info.spread} п. ===")

    for k in range(PERIODS):
        a, b = edges[k], edges[k + 1]
        ta = _dt.datetime.fromtimestamp(int(rates[a]["time"]), _dt.timezone.utc)
        tb = _dt.datetime.fromtimestamp(int(rates[b - 1]["time"]), _dt.timezone.utc)

        sig = [(i, entry_side(i, f, s, c)) for i in range(a, b - 1)]
        sig = [(i, sd) for i, sd in sig if sd]
        rnd = [(i, random.choice(("buy", "sell"))) for i in range(a, b - 1)
               if random.random() < 0.05]
        lng = [(i, "buy") for i in range(a, b - 1) if random.random() < 0.05]

        r_s1 = run(sig, o, h, l, atr, cost)
        r_rn = run(rnd, o, h, l, atr, cost)
        r_lg = run(lng, o, h, l, atr, cost)
        grand["s1"] += r_s1
        grand["random"] += r_rn
        grand["long"] += r_lg

        print(f" период {k + 1}: {ta:%Y-%m-%d} .. {tb:%Y-%m-%d}")
        report("S1", r_s1)
        report("контроль: случайно", r_rn)
        report("контроль: всегда buy", r_lg)

print("\n=== всё вместе, 4 пары x 3 периода ===")
for key, label in (("s1", "S1"), ("random", "контроль: случайно"),
                   ("long", "контроль: всегда buy")):
    report(label, grand[key])
print("\nбезубыточная точность при цели 2x стопа — 33.3%")

mt5.shutdown()
