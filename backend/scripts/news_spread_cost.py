"""What a release actually costs to trade through, measured from ticks.

The backtest charges one fixed spread per trade, taken from
`symbol_info().spread` — the quiet-market value. That is the one cost it
cannot get right around a release, because the spread is exactly what stops
being constant there: a broker widens it across a print, and the widening is
the main reason a news filter is worth having even when the price path
afterwards is unremarkable.

So this measures the real thing. For each high-importance release it pulls the
terminal's own bid/ask ticks and compares the spread at the release against
the same symbol's spread half an hour earlier, then converts the difference
into R using the same 2xATR stop the advisors use. The answer is what a trade
opened at that moment pays over one opened in the quiet.

    py -3.13 scripts/news_spread_cost.py --symbol EURUSD --releases 60
"""

import argparse
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

import MetaTrader5 as mt5

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import news_calendar as nc  # noqa: E402

# Minutes relative to the print. The first window is the baseline everything
# else is measured against; it sits before the blackout would even begin.
BUCKETS = [(-30, -10), (-10, -1), (-1, 0), (0, 1), (1, 2), (2, 5),
           (5, 15), (15, 30), (30, 60)]
BASELINE = (-30, -10)


def atr_points(sym, period=14):
    """ATR on H1 in points — the scale the stop is built from."""
    rates = mt5.copy_rates_from_pos(sym, mt5.TIMEFRAME_H1, 0, 500)
    if rates is None or len(rates) < period + 2:
        return None
    trs = []
    for i in range(1, len(rates)):
        h, l, pc = (float(rates[i]["high"]), float(rates[i]["low"]),
                    float(rates[i - 1]["close"]))
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return statistics.fmean(trs[-period:])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="EURUSD")
    ap.add_argument("--releases", type=int, default=60,
                    help="how many of the most recent releases to sample")
    ap.add_argument("--stop-atr", type=float, default=2.0)
    args = ap.parse_args()

    events = [e for e in nc.load()
              if e.timed and e.importance == "high"
              and e.currency in nc.currencies_for(args.symbol)]
    if not events:
        print("Календарь пуст. Сначала: py -3.13 scripts/news_fetch.py")
        return 1

    if not mt5.initialize():
        print("mt5.initialize failed:", mt5.last_error())
        return 1

    info = mt5.symbol_info(args.symbol)
    if info is None:
        print(f"нет символа {args.symbol}")
        mt5.shutdown()
        return 1
    point = info.point
    atr = atr_points(args.symbol)

    # Newest first: tick history is only kept for the recent past, and asking
    # for 2015 would return nothing and look like a quiet market.
    events.sort(key=lambda e: e.ts, reverse=True)

    buckets = defaultdict(list)
    used = skipped = 0
    for e in events:
        if used >= args.releases:
            break
        # copy_ticks_range reads its datetimes as UTC but compares them against
        # stamps that are really server wall clock, and the ticks come back on
        # that same scale. Both ends have to be converted or the whole sample
        # sits two hours away from the release and shows a flat spread.
        a = nc.server_dt(e.ts + timedelta(minutes=BUCKETS[0][0]))
        b = nc.server_dt(e.ts + timedelta(minutes=BUCKETS[-1][1]))
        ticks = mt5.copy_ticks_range(args.symbol, a, b, mt5.COPY_TICKS_ALL)
        if ticks is None or len(ticks) < 200:
            skipped += 1
            continue
        base = e.ts.timestamp()
        per = defaultdict(list)
        for t in ticks:
            bid, ask = float(t["bid"]), float(t["ask"])
            if bid <= 0 or ask <= 0 or ask < bid:
                continue
            mins = (nc.server_to_utc(float(t["time_msc"]) / 1000.0) - base) / 60.0
            for lo, hi in BUCKETS:
                if lo <= mins < hi:
                    per[(lo, hi)].append((ask - bid) / point)
                    break
        if BASELINE not in per or not per[BASELINE]:
            skipped += 1
            continue
        for k, v in per.items():
            if v:
                buckets[k].append(statistics.median(v))
        used += 1

    mt5.shutdown()

    if not used:
        print(f"Тиков не нашлось ни по одному релизу ({skipped} пропущено). "
              f"История тиков у брокера короткая — попробуйте меньше --releases "
              f"или более свежий период.")
        return 1

    span = f"{min(e.ts for e in events[:used]):%Y-%m-%d}"
    print(f"{args.symbol}: {used} релизов (пропущено {skipped} без тиков), "
          f"начиная с {span}")
    print(f"ATR(H1) = {atr / point:.0f} п., стоп {args.stop_atr:g}xATR = "
          f"{args.stop_atr * atr / point:.0f} п.\n")
    print("  окно, мин      спред, п.   к спокойному   стоимость входа, R")
    print("  " + "-" * 64)

    base_med = statistics.median(buckets[BASELINE])
    risk_points = args.stop_atr * atr / point if atr else None
    if base_med <= 0:
        print("Спред в спокойном окне вышел нулевым — сравнивать не с чем. "
              "Скорее всего тики не совпали с релизом по времени; проверьте "
              "server_dt/server_to_utc, прежде чем верить таблице ниже.")
        mt5.shutdown() if mt5.terminal_info() else None
        return 1
    for lo, hi in BUCKETS:
        vals = buckets.get((lo, hi))
        if not vals:
            continue
        med = statistics.median(vals)
        ratio = med / base_med if base_med > 0 else 0.0
        extra = (med - base_med) / risk_points if risk_points else 0.0
        tag = "  <- спокойный рынок" if (lo, hi) == BASELINE else ""
        print(f"  {lo:+4d} .. {hi:+4d}   {med:8.1f}   {ratio:9.2f}x   "
              f"{extra:+15.4f}{tag}")

    worst = max(((k, statistics.median(v)) for k, v in buckets.items()),
                key=lambda kv: kv[1])
    extra = (worst[1] - base_med) / risk_points if risk_points else 0.0
    print()
    print(f"Худшее окно {worst[0][0]:+d}..{worst[0][1]:+d} мин: "
          f"{worst[1]:.1f} п. против {base_med:.1f} п. в спокойном рынке "
          f"({worst[1] / base_med:.1f}x)")
    print(f"Переплата за вход в этот момент: {extra:+.4f}R")
    print()
    print("Это та часть издержек, которой в бэктесте нет вообще: он берёт спред")
    print("постоянным. Сравнивать нужно с преимуществом правила над случайным")
    print("входом — если переплата того же порядка, торговля сквозь релиз")
    print("съедает край, даже когда путь цены после него ничем не хуже.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
