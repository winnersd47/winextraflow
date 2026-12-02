"""One market outcome is one trade in the public record, whoever posted it.

The same publisher sends each idea into two channels (`beststocksru` and
`ricesignal`). Per provider that is correct bookkeeping — each really sent it —
and `mark_duplicate_signals` deliberately leaves it alone. But the published
record counts trades, and the count decides when the aggregate percentage is
allowed out: on 2026-12-02 the page held 17 rows against 15 distinct trades, so
it would have unlocked two trades early, while the channel post (which grouped)
and the page disagreed about how many trades there were.

New file rather than an edit to test_record_is_published_only.py, which pins the
published-only rule and is not touched.
"""
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.track_record import (_closed_real, group_outcomes, outcome_key,
                                  summary)
from app.models.provider import Provider, ProviderSource
from app.models.signal import Signal, SignalAction, SignalStatus

CLOSE = datetime(2026, 10, 16, 16, 17, 20)      # naive, as SQLite returns it


async def _provider(db: AsyncSession, name: str) -> Provider:
    p = Provider(id=uuid.uuid4(), name=name, source=ProviderSource.TELEGRAM,
                 is_seed=False)
    db.add(p)
    await db.commit()
    return p


def _sent(provider_id, msg_id, **kw) -> Signal:
    base = dict(
        id=uuid.uuid4(), provider_id=provider_id, ticker="CVX",
        action=SignalAction.BUY, entry_price=205.15, take_profit=222.47,
        stop_loss=202.16, status=SignalStatus.CLOSED_TP, ai_confidence=0.7,
        raw_message="", tg_vip_message_id=msg_id,
        created_at=CLOSE - timedelta(days=8), updated_at=CLOSE,
    )
    base.update(kw)
    return Signal(**base)


# ═══════════════════════════════════════════════════════════════════════
# The record
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.asyncio
async def test_two_channels_one_trade_count_once(db: AsyncSession):
    a = await _provider(db, "Twin A")
    b = await _provider(db, "Twin B")
    db.add_all([_sent(a.id, 362), _sent(b.id, 363)])
    await db.commit()

    assert len(await _closed_real(db)) == 1
    assert (await summary(db=db))["closed_trades"] == 1


@pytest.mark.asyncio
async def test_the_ungrouped_view_still_sees_both(db: AsyncSession):
    """The channel post groups for itself so it can say the trade went out in
    two channels, which needs the raw rows."""
    a = await _provider(db, "Twin A")
    b = await _provider(db, "Twin B")
    db.add_all([_sent(a.id, 362), _sent(b.id, 363)])
    await db.commit()

    assert len(await _closed_real(db, collapse=False)) == 2


@pytest.mark.asyncio
async def test_the_older_row_is_the_one_kept(db: AsyncSession):
    a = await _provider(db, "Twin A")
    b = await _provider(db, "Twin B")
    older = _sent(a.id, 362, created_at=CLOSE - timedelta(days=9))
    newer = _sent(b.id, 363, created_at=CLOSE - timedelta(days=8))
    db.add_all([newer, older])
    await db.commit()

    [kept] = await _closed_real(db)
    assert kept.tg_vip_message_id == 362


@pytest.mark.asyncio
async def test_the_same_setup_reposted_later_is_a_second_trade(db: AsyncSession):
    """A source re-posting a setup days later is two trades. Merging them would
    hide trades, which is the opposite mistake."""
    a = await _provider(db, "Reposter")
    db.add_all([_sent(a.id, 1),
                _sent(a.id, 2, updated_at=CLOSE + timedelta(days=3))])
    await db.commit()

    assert len(await _closed_real(db)) == 2


@pytest.mark.asyncio
async def test_a_win_and_a_loss_from_one_entry_are_two_trades(db: AsyncSession):
    a = await _provider(db, "Split")
    db.add_all([_sent(a.id, 1),
                _sent(a.id, 2, status=SignalStatus.CLOSED_SL)])
    await db.commit()

    assert len(await _closed_real(db)) == 2


@pytest.mark.asyncio
async def test_distinct_trades_are_untouched(db: AsyncSession):
    """The common case must stay exactly as it was."""
    a = await _provider(db, "Plain")
    db.add_all([_sent(a.id, 100 + i, ticker=f"T{i}") for i in range(12)])
    await db.commit()

    assert len(await _closed_real(db)) == 12
    assert (await summary(db=db))["closed_trades"] == 12


@pytest.mark.asyncio
async def test_twins_cannot_carry_the_record_past_min_sample(db: AsyncSession):
    """The failure this exists for: enough duplicate rows to clear the
    threshold on their own. 16 trades each sent twice is 32 rows, but 16
    observations, and 16 is not enough."""
    a = await _provider(db, "Twin A")
    b = await _provider(db, "Twin B")
    for i in range(16):
        db.add(_sent(a.id, 1000 + i, ticker=f"X{i}"))
        db.add(_sent(b.id, 2000 + i, ticker=f"X{i}"))
    await db.commit()

    assert len(await _closed_real(db, collapse=False)) == 32
    s = await summary(db=db)
    assert s["enough_data"] is False
    assert s["closed_trades"] == 16


# ═══════════════════════════════════════════════════════════════════════
# The key
# ═══════════════════════════════════════════════════════════════════════

def _ns(**over):
    base = dict(ticker="CVX", action=SimpleNamespace(value="buy"),
                entry_price=205.15, status=SimpleNamespace(value="closed_tp"),
                updated_at=CLOSE, created_at=CLOSE - timedelta(days=8))
    base.update(over)
    return SimpleNamespace(**base)


def test_seconds_do_not_split_a_trade():
    """Two channels close the same trade within the same monitor pass, a few
    seconds apart. Seconds are not identity."""
    a = _ns(updated_at=CLOSE.replace(second=5))
    b = _ns(updated_at=CLOSE.replace(second=47))
    assert outcome_key(a) == outcome_key(b)


def test_a_different_minute_does_split_a_trade():
    a = _ns(updated_at=CLOSE)
    b = _ns(updated_at=CLOSE + timedelta(minutes=1))
    assert outcome_key(a) != outcome_key(b)


def test_missing_levels_do_not_crash_the_key():
    assert outcome_key(_ns(entry_price=None, updated_at=None))


def test_group_outcomes_keeps_every_row():
    rows = [_ns(), _ns(), _ns(ticker="HBAN")]
    groups = group_outcomes(rows)
    assert sorted(len(g) for g in groups) == [1, 2]
    assert sum(len(g) for g in groups) == len(rows)
