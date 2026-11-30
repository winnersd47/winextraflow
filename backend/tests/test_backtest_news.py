"""The harness's news logic, where a bug would change a verdict in silence.

The partition decides whether the filter is reported as working. The surprise
scale decides whether the directional rule looks like an edge. Both produce a
clean-looking table when wrong — a z-score fitted over the whole sample gives
a very good sigma, which is exactly the problem.
"""

import importlib.util
import statistics
from datetime import datetime, timezone
from pathlib import Path

import pytest

from app.services import news_calendar as nc

# The harness is a script, not a package module.
_PATH = Path(__file__).resolve().parents[1] / "scripts" / "strategy_backtest.py"
_spec = importlib.util.spec_from_file_location("strategy_backtest", _PATH)
bt = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bt)


def utc(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)


def ev(ts, event="CPI y/y", currency="USD", actual="", forecast=""):
    return nc.Event(ts=ts, currency=currency, importance="high", timed=True,
                    event=event, actual=actual, forecast=forecast, previous="")


def trade(enter, exit_=None, r=0.0, hour=0):
    return bt.Trade(r=r, rr=2.0, enter=enter,
                    exit=exit_ if exit_ else enter + 1, hour=hour)


@pytest.fixture
def quiet_calendar():
    """No calendar floor, so fixtures are not filtered out by date."""
    saved = dict(bt.NEWS)
    bt.NEWS["start"] = None
    yield
    bt.NEWS.clear()
    bt.NEWS.update(saved)


# ═══════════════════════════════════════════════════════════════════════
# Splitting a rule's own trades by what the calendar was doing
# ═══════════════════════════════════════════════════════════════════════

def test_split_puts_each_trade_in_exactly_one_bucket(quiet_calendar):
    base = utc(2026, 3, 10, 12, 0).timestamp()
    d = {"utc": [base + i * 300 for i in range(40)],
         "black": [(base + 10 * 300, base + 12 * 300)]}
    trades = [trade(2, 4), trade(11, 13), trade(5, 20), trade(30, 35)]
    a, b, c = bt.split_by_news(trades, d)
    assert len(a) + len(b) + len(c) == len(trades)
    assert [t.enter for t in a] == [11]          # opened inside
    assert [t.enter for t in b] == [5]           # opened clear, held through
    assert sorted(t.enter for t in c) == [2, 30]


def test_a_trade_opened_in_a_window_is_not_also_counted_as_held(quiet_calendar):
    """Otherwise the same trade would appear in two columns and the gap would
    be computed against a bucket that contains it."""
    base = utc(2026, 3, 10, 12, 0).timestamp()
    d = {"utc": [base + i * 300 for i in range(40)],
         "black": [(base + 10 * 300, base + 12 * 300)]}
    a, b, c = bt.split_by_news([trade(11, 30)], d)
    assert len(a) == 1 and not b and not c


def test_trades_before_the_calendar_starts_are_dropped():
    """H4 reaches 2002 and D1 1992 while the cache starts 2015. Counting those
    as 'clear' would credit the filter with a decade nobody has data for."""
    base = utc(2026, 3, 10, 12, 0).timestamp()
    d = {"utc": [base + i * 300 for i in range(40)], "black": []}
    saved = bt.NEWS["start"]
    try:
        bt.NEWS["start"] = base + 20 * 300
        a, b, c = bt.split_by_news([trade(5), trade(25)], d)
        assert len(a) + len(b) + len(c) == 1
        assert c[0].enter == 25
    finally:
        bt.NEWS["start"] = saved


@pytest.mark.parametrize("enter,exit_,expect", [
    (9, 10, "held"),      # window opens exactly at the exit bar
    (12, 20, "in"),       # entry on the exact window end
    (13, 20, "clear"),    # one bar past it
])
def test_window_boundaries(enter, exit_, expect, quiet_calendar):
    base = utc(2026, 3, 10, 12, 0).timestamp()
    d = {"utc": [base + i * 300 for i in range(40)],
         "black": [(base + 10 * 300, base + 12 * 300)]}
    a, b, c = bt.split_by_news([trade(enter, exit_)], d)
    got = "in" if a else ("held" if b else "clear")
    assert got == expect


def test_window_between_matches_brute_force():
    """The overlap test is a binary search; it is checked against the obvious
    version rather than trusted."""
    wins = [(100.0, 200.0), (500.0, 600.0), (1000.0, 1100.0)]
    for a in range(0, 1300, 7):
        for span in (0, 1, 50, 400):
            b = a + span
            brute = any(lo <= b and hi >= a for lo, hi in wins)
            assert bt._window_between(float(a), float(b), wins) == brute, (a, b)


def test_no_windows_means_everything_is_clear(quiet_calendar):
    base = utc(2026, 3, 10, 12, 0).timestamp()
    d = {"utc": [base + i * 300 for i in range(40)], "black": []}
    a, b, c = bt.split_by_news([trade(5), trade(20)], d)
    assert not a and not b and len(c) == 2


# ═══════════════════════════════════════════════════════════════════════
# The verdict built from that split
# ═══════════════════════════════════════════════════════════════════════

def test_verdict_sign_means_the_filter_helps():
    """Positive gap must mean "in-window trades are worse". A flipped sign
    would recommend trading the noise."""
    worse = [trade(i, r=-1.0) for i in range(10)]
    better = [trade(i, r=+2.0) for i in range(10)]
    v = bt.news_verdict(worse, [], better)
    assert v["gap"] > 0
    v2 = bt.news_verdict(better, [], worse)
    assert v2["gap"] < 0


def test_hour_matching_removes_a_pure_session_effect():
    """The confound this exists for, made explicit.

    Every release lands in hour 13 and every quiet entry in hour 3. Hour 13 is
    simply a better hour here — both its in-window and its clear trades return
    +1.0 — so the raw comparison reports the window as a large gain while the
    hour-matched one correctly reports nothing.
    """
    opened_in = [trade(i, r=+1.0, hour=13) for i in range(20)]
    clear = ([trade(100 + i, r=+1.0, hour=13) for i in range(20)]
             + [trade(200 + i, r=-1.0, hour=3) for i in range(200)])
    v = bt.news_verdict(opened_in, [], clear)
    assert v["gap"] < -0.5          # raw: the window looks much better
    assert v["gap_hour"] == pytest.approx(0.0)
    assert v["n_hours"] == 1


def test_hour_matching_keeps_a_real_effect():
    """And it must not flatten a genuine difference inside the same hour."""
    opened_in = [trade(i, r=-1.0, hour=13) for i in range(20)]
    clear = [trade(100 + i, r=+1.0, hour=13) for i in range(20)]
    v = bt.news_verdict(opened_in, [], clear)
    assert v["gap_hour"] == pytest.approx(2.0)


def test_hours_without_a_counterpart_are_skipped_not_imputed():
    """Filling a missing hour from the pooled average would put the session
    effect straight back in."""
    opened_in = [trade(i, r=0.0, hour=13) for i in range(10)] \
        + [trade(50 + i, r=-5.0, hour=21) for i in range(10)]
    clear = [trade(100 + i, r=+1.0, hour=13) for i in range(10)]
    v = bt.news_verdict(opened_in, [], clear)
    assert v["n_hours"] == 1
    assert v["gap_hour"] == pytest.approx(1.0)   # hour 21 contributes nothing


def test_verdict_without_both_sides_is_none_not_zero():
    """A rule whose every trade is inside a window — N1 by construction — has
    nothing to compare against, and must not report a gap of zero."""
    v = bt.news_verdict([trade(1, r=1.0)], [], [])
    assert v["gap"] is None and v["sigma"] is None


# ═══════════════════════════════════════════════════════════════════════
# The surprise scale must not see the future
# ═══════════════════════════════════════════════════════════════════════

def test_no_z_before_enough_history():
    events = [ev(utc(2026, 1, 1 + i), actual=f"{i}", forecast="0")
              for i in range(bt.MIN_SURPRISE_HISTORY)]
    bt._SURPRISE_CACHE.clear()
    assert bt._surprise_z(events) == {}


def test_z_uses_only_earlier_releases():
    """Scale from the whole sample would leak the future into every entry —
    and would look like a better edge, not a worse one."""
    diffs = [1.0, -2.0, 3.0, -1.0, 2.0, -3.0, 1.5, -1.5, 2.5, -2.5, 40.0, 1.0]
    events = [ev(utc(2026, 1, 1 + i), actual=f"{v}", forecast="0")
              for i, v in enumerate(diffs)]
    bt._SURPRISE_CACHE.clear()
    out = bt._surprise_z(events)

    n = bt.MIN_SURPRISE_HISTORY
    for k in range(n, len(diffs)):
        sd = statistics.pstdev(diffs[:k])
        want = (diffs[k] / sd) * nc.direction_of("CPI y/y")
        got = dict(out[events[k].epoch])["USD"]
        assert got == pytest.approx(want), f"release {k}"

    # The 40.0 outlier must read as huge against the quiet history before it.
    # Fitted over the whole sample its own size would inflate the scale and
    # shrink it towards ordinary.
    assert dict(out[events[10].epoch])["USD"] > 15


def test_direction_sign_is_applied():
    """Same numbers, opposite event: a higher unemployment rate is a weaker
    currency, so the z must come back negated."""
    diffs = [1.0, -2.0, 3.0, -1.0, 2.0, -3.0, 1.5, -1.5, 5.0]
    mk = lambda name: [ev(utc(2026, 1, 1 + i), event=name, actual=f"{v}",
                          forecast="0") for i, v in enumerate(diffs)]
    bt._SURPRISE_CACHE.clear()
    up = bt._surprise_z(mk("CPI y/y"))
    bt._SURPRISE_CACHE.clear()
    down = bt._surprise_z(mk("Unemployment Rate"))
    k = utc(2026, 1, 9).timestamp()
    assert dict(up[k])["USD"] == pytest.approx(-dict(down[k])["USD"])
    assert dict(up[k])["USD"] > 0


# ═══════════════════════════════════════════════════════════════════════
# Turning a surprise into a side for a particular pair
# ═══════════════════════════════════════════════════════════════════════

def _bars(start, count, step=300):
    return {"c": [1.0] * count,
            "utc": [start + i * step for i in range(count)]}


def test_base_and_quote_push_opposite_ways():
    base = utc(2026, 6, 10, 12, 0).timestamp()
    diffs = [1.0, -2.0, 3.0, -1.0, 2.0, -3.0, 1.5, -1.5, 5.0]
    usd = [ev(utc(2026, 1, 1 + i), actual=f"{v}", forecast="0")
           for i, v in enumerate(diffs)]
    # The release lands inside bar 5.
    usd[-1] = ev(datetime.fromtimestamp(base + 5 * 300 + 60, timezone.utc),
                 actual="5.0", forecast="0")

    d = _bars(base, 20)
    bt._SURPRISE_CACHE.clear()
    eur_quote = bt._surprise_sides(d, "EURUSD", usd)
    bt._SURPRISE_CACHE.clear()
    usd_base = bt._surprise_sides(d, "USDJPY", usd)

    assert eur_quote[5] < 0        # stronger USD pushes EURUSD down
    assert usd_base[5] > 0         # stronger USD pushes USDJPY up
    assert eur_quote[5] == pytest.approx(-usd_base[5])


def test_opposing_releases_on_one_bar_cancel():
    """If both currencies surprise the same way, the pair has no case and the
    honest answer is no trade."""
    base = utc(2026, 6, 10, 12, 0).timestamp()
    diffs = [1.0, -2.0, 3.0, -1.0, 2.0, -3.0, 1.5, -1.5]
    at = datetime.fromtimestamp(base + 5 * 300 + 60, timezone.utc)
    events = []
    for cur in ("EUR", "USD"):
        events += [ev(utc(2026, 1, 1 + i), currency=cur, actual=f"{v}",
                      forecast="0") for i, v in enumerate(diffs)]
        events.append(ev(at, currency=cur, actual="5.0", forecast="0"))

    bt._SURPRISE_CACHE.clear()
    sides = bt._surprise_sides(_bars(base, 20), "EURUSD", events)
    assert sides[5] == pytest.approx(0.0)
    assert bt.news_surprise(5, {"surprise": sides}) is None


def test_unrelated_currency_moves_nothing():
    base = utc(2026, 6, 10, 12, 0).timestamp()
    diffs = [1.0, -2.0, 3.0, -1.0, 2.0, -3.0, 1.5, -1.5]
    at = datetime.fromtimestamp(base + 5 * 300 + 60, timezone.utc)
    jpy = [ev(utc(2026, 1, 1 + i), currency="JPY", actual=f"{v}", forecast="0")
           for i, v in enumerate(diffs)]
    jpy.append(ev(at, currency="JPY", actual="5.0", forecast="0"))
    bt._SURPRISE_CACHE.clear()
    assert all(v == 0.0 for v in bt._surprise_sides(_bars(base, 20), "EURUSD", jpy))


def test_fade_is_the_exact_opposite_of_the_surprise_rule():
    d = {"surprise": [0.0, 2.0, -2.0, 0.5]}
    assert bt.news_surprise(1, d) == "buy" and bt.news_fade(1, d) == "sell"
    assert bt.news_surprise(2, d) == "sell" and bt.news_fade(2, d) == "buy"
    assert bt.news_surprise(3, d) is None and bt.news_fade(3, d) is None


def test_strong_rule_is_a_strict_subset():
    d = {"surprise": [1.5, 2.5]}
    assert bt.news_surprise(0, d) == "buy"
    assert bt.news_surprise_strong(0, d) is None
    assert bt.news_surprise_strong(1, d) == "buy"


# ═══════════════════════════════════════════════════════════════════════
# The control's own reproducibility
# ═══════════════════════════════════════════════════════════════════════

def test_control_draws_do_not_depend_on_the_rest_of_the_run():
    """A shared RNG stream made the yardstick move when the set of strategies
    changed: the same rule on the same bars scored +3.37 sigma in a sweep and
    +5.54 alone, its own trades identical both times."""
    a = bt.cell_rng("S2 +сессия", "EURUSD", "M5", 0).sample(range(1000), 20)
    b = bt.cell_rng("S2 +сессия", "EURUSD", "M5", 0).sample(range(1000), 20)
    other = bt.cell_rng("S1 как задумано", "EURUSD", "M5", 0).sample(range(1000), 20)
    assert a == b
    assert a != other


def test_cell_rng_is_stable_across_processes():
    """Seeded by crc32, not hash(): Python randomises string hashing per
    process, so a hash-seeded control would differ between runs of the same
    command and no result would reproduce."""
    import subprocess
    import sys
    code = (
        "import importlib.util,sys;"
        f"s=importlib.util.spec_from_file_location('bt', r'{_PATH}');"
        "m=importlib.util.module_from_spec(s);s.loader.exec_module(m);"
        "print(m.cell_rng('x','EURUSD','M5',1).randint(0,10**9))"
    )
    env_runs = [subprocess.run([sys.executable, "-c", code],
                               capture_output=True, text=True).stdout.strip()
                for _ in range(2)]
    assert env_runs[0] == env_runs[1] != ""
    assert env_runs[0] == str(bt.cell_rng("x", "EURUSD", "M5", 1).randint(0, 10**9))
