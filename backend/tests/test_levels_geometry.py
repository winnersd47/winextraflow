"""The constructed risk/reward must survive every level of volatility.

signal_levels promises "R:R 1:2 by construction" — a 2xATR stop against a 4xATR
target. That promise used to hold only for instruments whose volatility landed
between the floor and the cap. Below roughly 0.25% ATR the stop was pinned at a
flat 1% while the target was still computed as 4xATR, so the target ended up
NEARER than the stop and the ratio inverted.

It was not theoretical. Ten MT5 forex signals were stored on 2026-11-25 with a
recorded R:R between 0.11 and 0.18: an advisor asking for a 9-point stop and an
18-point target had its stop moved to 159 points. A signal shaped like that
needs 88% accuracy to break even, and it reaches its target most of the time —
so it produces a flattering win rate while losing money, which is the single
most misleading shape a track record can take.

These tests fix the ratio across four orders of magnitude of ATR, from a forex
pair on H1 to a volatile altcoin. Everything is offline: `derived=False` skips
the live-price fetch and `atr_override` skips the candle fetch.
"""
import pytest

from app.services import signal_levels
from app.services.signal_levels import resolve_levels

# ATR as a fraction of price: EURUSD H1, a quiet large cap, a normal stock,
# a lively stock, crypto, a volatile altcoin.
VOLATILITIES = [0.00058, 0.0020, 0.010, 0.020, 0.048, 0.090]


def rr(entry, stop, target):
    risk = abs(entry - stop)
    assert risk > 0, "стоп совпал со входом — риск не определён"
    return abs(target - entry) / risk


@pytest.mark.asyncio
@pytest.mark.parametrize("atr", VOLATILITIES)
@pytest.mark.parametrize("action", ["buy", "sell"])
async def test_a_source_that_already_follows_the_rule_is_left_alone(atr, action):
    """2xATR stop, 4xATR target in — the same ratio out, at any volatility."""
    entry = 100.0
    sign = 1 if action == "buy" else -1
    stop = entry * (1 - sign * 2 * atr)
    target = entry * (1 + sign * 4 * atr)

    lv = await resolve_levels("TEST", action, entry, target, stop, atr_override=atr)

    assert lv["usable"]
    got = rr(entry, lv["stop_loss"], lv["take_profit"])
    assert got == pytest.approx(2.0, rel=0.02), (
        f"ATR {atr:.3%}: R:R стал {got:.2f} вместо 2.0 — "
        f"стоп {lv['stop_loss']}, цель {lv['take_profit']}, заметки {lv['notes']}"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("atr", VOLATILITIES)
async def test_a_stop_inside_the_noise_is_widened_and_the_target_follows_it(atr):
    """Widening the stop must move the target too, or the ratio inverts.

    This is the exact shape that broke: the stop was replaced, the target was
    not recomputed against the replacement.
    """
    entry = 100.0
    stop = entry * (1 - 0.3 * atr)          # far too tight: under one ATR
    target = entry * (1 + 4 * atr)

    lv = await resolve_levels("TEST", "buy", entry, target, stop, atr_override=atr)

    assert lv["stop_loss"] > 0
    assert lv["stop_loss"] < stop, "стоп внутри шума должен быть расширен"
    got = rr(entry, lv["stop_loss"], lv["take_profit"])
    assert got >= 1.0, (
        f"ATR {atr:.3%}: после расширения стопа R:R = {got:.2f}; цель ближе стопа, "
        f"такой сигнал убыточен при любой разумной точности. Заметки: {lv['notes']}"
    )


@pytest.mark.asyncio
async def test_the_production_forex_case_that_broke():
    """The first USDJPY signal of 2026-11-26, with the numbers as they were sent.

    ATR is read back from the advisor's own stop rather than guessed: WEF_Common
    places the stop at exactly 2xATR, so the 0.090 between entry and stop makes
    one ATR 0.045, or 0.0283% of price. Passing the stop distance itself as the
    ATR puts the source's stop marginally under one ATR, which trips the
    noise-widening branch and measures that branch instead of this case.
    """
    entry, target, stop = 159.173, 159.354, 159.083
    atr = (entry - stop) / 2 / entry        # 2 x ATR is the stop, by construction

    lv = await resolve_levels("USDJPY", "buy", entry, target, stop, atr_override=atr)

    got = rr(entry, lv["stop_loss"], lv["take_profit"])
    assert got >= 1.0, f"записанный R:R {got:.2f} — повторение дефекта 2026-11-25"
    assert lv["stop_loss"] == pytest.approx(stop, rel=1e-6), (
        "стоп советника был выставлен по его собственному ATR и шире одного ATR — "
        "переписывать его нечем и незачем"
    )


def test_the_absolute_floor_stays_a_sanity_guard():
    """A flat percentage floor must never dominate the volatility one.

    One ATR of EURUSD on H1 is about 0.06%. A floor anywhere near 1% binds on
    every forex pair and on quiet equities, which is how the ratio inverted.
    """
    assert signal_levels.MIN_STOP_PCT <= 0.001, (
        f"MIN_STOP_PCT = {signal_levels.MIN_STOP_PCT:.2%} снова выше типичного ATR "
        f"форекс-пары — порог перестал быть страховкой и стал стратегией"
    )
    assert signal_levels.MIN_STOP_ATR >= 1.0, (
        "защита от стопа внутри шума держится на MIN_STOP_ATR; ослабив её, "
        "мы останемся без неё вовсе"
    )
    assert signal_levels.RR_BY_CONSTRUCTION == pytest.approx(
        signal_levels.TP_ATR_MULT / signal_levels.STOP_ATR_MULT)
