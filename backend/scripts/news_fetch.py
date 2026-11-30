"""Download the economic calendar into the local cache.

    py -3.13 scripts/news_fetch.py --from 2015-01

Re-running fills gaps: months already in the cache are not re-fetched, so an
interrupted download resumes where it stopped. The current month is always
re-fetched, since it is still filling in. `--refresh` re-downloads everything,
which is what to use after the feed revises history.
"""

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services import news_calendar as nc  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", default="2015-01",
                    help="first month, YYYY-MM (default 2015-01)")
    ap.add_argument("--to", dest="end", default=None,
                    help="last month, YYYY-MM (default: this month)")
    ap.add_argument("--out", default=None, help="cache path")
    ap.add_argument("--refresh", action="store_true",
                    help="re-download every month instead of filling gaps")
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(message)s",
                        stream=sys.stdout)

    try:
        sy, sm = (int(x) for x in args.start.split("-"))
        start = date(sy, sm, 1)
    except ValueError:
        print(f"не разобрал --from {args.start!r}, нужен формат YYYY-MM")
        return 2
    if args.end:
        ey, em = (int(x) for x in args.end.split("-"))
        end = date(ey, em, 1)
    else:
        today = date.today()
        end = date(today.year, today.month, 1)

    out_path = Path(args.out) if args.out else nc.STORE_PATH
    have = [] if args.refresh else nc.load(out_path)
    done = {(e.ts.year, e.ts.month) for e in have}
    # The current month is still filling in, so it is always re-fetched.
    done.discard((end.year, end.month))
    wanted = nc.months_between(start, end)
    todo = [ym for ym in wanted if ym not in done]

    print(f"Календарь: {start:%Y-%m} .. {end:%Y-%m}")
    if have:
        print(f"В кэше уже {len(have)} событий за {len(done)} мес.; "
              f"докачать {len(todo)}")
    if not todo:
        print("Нечего качать — кэш полон.")
        cov = nc.coverage(have)
        print(f"  событий {cov['count']}  период {cov['first'][:10]} .. "
              f"{cov['last'][:10]}")
        return 0

    fetched: list[nc.Event] = []

    def checkpoint(y, m, got):
        """Save after every month. The feed rate-limits, and a download that
        loses two hours of work to one 403 will not get re-run."""
        fetched.extend(got)
        try:
            nc.save(nc.merge(have, fetched), out_path)
        except Exception as exc:          # never let a save kill the download
            print(f"  (не удалось сохранить промежуточный кэш: {exc})")

    failed = None
    try:
        nc.fetch_range(start, end, skip=done, on_month=checkpoint)
    except Exception as exc:
        failed = f"{type(exc).__name__}: {exc}"

    events = nc.merge(have, fetched)
    if not events:
        print(f"ОШИБКА: источник не вернул ни одного события ({failed})")
        return 1

    path = nc.save(events, out_path)
    if failed:
        print()
        print(f"ЗАГРУЗКА ОБОРВАЛАСЬ: {failed}")
        print("Скачанное сохранено; запустите скрипт снова, чтобы докачать.")
    cov = nc.coverage(events)
    size_kb = path.stat().st_size / 1024.0

    print()
    print(f"Сохранено: {path}  ({size_kb:.0f} KB)")
    print(f"  событий          {cov['count']}")
    print(f"  период           {cov['first'][:10]} .. {cov['last'][:10]}")
    print(f"  высокой важности {cov['high']}")
    print(f"  со временем      {cov['timed']}")
    print(f"  с направлением   {cov['tradable']}  "
          f"(есть прогноз, факт и однозначный знак)")
    print(f"  валюты           {', '.join(cov['currencies'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
