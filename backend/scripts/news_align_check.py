"""Prove the calendar lines up with the bars, instead of assuming it.

Every blackout window rests on one arithmetic claim: that a release stamped
12:30 UTC lands on the bar the broker stamps 14:30 in winter and 15:30 in
summer. Get the zone or the DST rule wrong and the gate blacks out an unrelated
hour while leaving the release itself tradable — and nothing would complain,
because a wrong window still produces a tidy-looking table.

So this does not check the arithmetic against itself. It shifts the calendar
against the bars from -3h to +3h and measures, at each offset, how much wider
the bar containing a release is than a normal bar of that weekday and hour. If
the alignment is right the curve peaks at zero. If it peaks at +1h in summer,
the DST handling is wrong and the number says by how much.

    py -3.13 scripts/news_align_check.py --symbol EURUSD --timeframe M5
"""

import argparse
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

import MetaTrader5 as mt5

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import news_calendar as nc  # noqa: E402

OFFSETS_MIN = list(range(-180, 181, 15))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="EURUSD")
    ap.add_argument("--timeframe", default="M5")
    ap.add_argument("--currency", default="USD",
                    help="whose releases to test (USD has the most)")
    ap.add_argument("--bars", type=int, default=65_000)
    args = ap.parse_args()

    events = [e for e in nc.load()
              if e.timed and e.importance == "high" and e.currency == args.currency]
    if not events:
        print(f"Календарь пуст или нет событий по {args.currency}. "
              f"Сначала: py -3.13 scripts/news_fetch.py")
        return 1

    tf = getattr(mt5, "TIMEFRAME_" + args.timeframe.upper(), None)
    if tf is None:
        print(f"неизвестный таймфрейм: {args.timeframe}")
        return 2
    if not mt5.initialize():
        print("mt5.initialize failed:", mt5.last_error())
        return 1
    rates = mt5.copy_rates_from_pos(args.symbol, tf, 0, args.bars)
    if rates is None or len(rates) < 1000:
        rates = mt5.copy_rates_from_pos(args.symbol, tf, 0, args.bars)
    mt5.shutdown()
    if rates is None or len(rates) < 1000:
        print("недостаточно баров")
        return 1

    # Bars, in true UTC, with their range measured in units of the typical
    # range for that weekday-and-hour. Normalising this way matters: releases
    # cluster at active hours, so an un-normalised test would "confirm"
    # alignment at any offset that happens to land inside the London session.
    utc = [nc.server_to_utc(int(r["time"])) for r in rates]
    rng = [float(r["high"]) - float(r["low"]) for r in rates]
    step = statistics.median(utc[i + 1] - utc[i] for i in range(min(500, len(utc) - 1)))

    slot = defaultdict(list)
    for t, g in zip(utc, rng):
        dt = datetime.fromtimestamp(t, timezone.utc)
        slot[(dt.weekday(), dt.hour, dt.minute)].append(g)
    typical = {k: statistics.median(v) for k, v in slot.items() if v}

    norm = []
    for t, g in zip(utc, rng):
        dt = datetime.fromtimestamp(t, timezone.utc)
        base = typical.get((dt.weekday(), dt.hour, dt.minute), 0.0)
        norm.append(g / base if base > 0 else None)

    first, last = utc[0], utc[-1]
    stamps = sorted(e.epoch for e in events if first <= e.epoch <= last)
    if len(stamps) < 30:
        print(f"в пределах истории только {len(stamps)} релизов — мало для вывода")
        return 1

    print(f"{args.symbol} {args.timeframe.upper()}: {len(rates)} баров, "
          f"{datetime.fromtimestamp(first, timezone.utc):%Y-%m-%d} .. "
          f"{datetime.fromtimestamp(last, timezone.utc):%Y-%m-%d}")
    print(f"релизов {args.currency} высокой важности в этом окне: {len(stamps)}")
    print(f"шаг бара {step / 60:.0f} мин\n")
    print("  сдвиг      размах бара с релизом, в своих обычных размахах")
    print("  " + "-" * 62)

    best = None
    for off in OFFSETS_MIN:
        shifted = [s + off * 60 for s in stamps]
        vals = []
        j = 0
        for s in shifted:
            while j + 1 < len(utc) and utc[j + 1] <= s:
                j += 1
            if utc[j] <= s < utc[j] + step and norm[j] is not None:
                vals.append(norm[j])
        if len(vals) < 20:
            continue
        med = statistics.median(vals)
        bar = "█" * int(round(med * 12))
        mark = "   <<< ожидаемый максимум" if off == 0 else ""
        print(f"  {off:+5d} мин  {med:5.2f}x  n={len(vals):4d}  {bar}{mark}")
        if best is None or med > best[1]:
            best = (off, med)

    print()
    if best is None:
        print("не удалось сопоставить ни одного релиза с баром")
        return 1
    off, med = best
    print(f"максимум на сдвиге {off:+d} мин ({med:.2f}x)")
    if off == 0:
        print("ВЫРАВНИВАНИЕ ВЕРНОЕ: пик приходится ровно на нулевой сдвиг.")
        return 0
    print(f"ВЫРАВНИВАНИЕ СБИТО на {off:+d} мин. Окна блэкаута встанут не на те "
          f"бары; чинить server_to_utc, а не продолжать измерения.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
