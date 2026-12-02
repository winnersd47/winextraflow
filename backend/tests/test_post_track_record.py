"""The journal posted into the channel, pinned where it would flatter itself.

Built because the site has been answering `402 Payment required` since
2026-11-30 while three broadcasts linked to it. The journal is the evidence
this platform offers; it has to be reachable, and it has to be right.
"""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "post_track_record.py"
_spec = importlib.util.spec_from_file_location("post_track_record", _PATH)
ptr = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ptr)

T0 = datetime(2026, 10, 16, 16, 17, tzinfo=timezone.utc)


def sig(ticker="CVX", action="buy", entry=205.15, tp=222.47, sl=202.16,
        status="closed_tp", closed=T0):
    return SimpleNamespace(
        ticker=ticker, action=SimpleNamespace(value=action),
        entry_price=entry, take_profit=tp, stop_loss=sl,
        status=SimpleNamespace(value=status),
        updated_at=closed, created_at=closed - timedelta(days=8),
    )


# ═══════════════════════════════════════════════════════════════════════
# One market outcome, one line
# ═══════════════════════════════════════════════════════════════════════

def test_same_trade_from_two_channels_collapses():
    """The same publisher posts each idea into two separate channels, so HBAN
    and CVX each appeared twice with identical entry, levels, close and result.
    Per provider that is correct bookkeeping; in a journal it is the record
    counting one outcome twice."""
    out = ptr.collapse([(sig(), 8.45), (sig(), 8.45)])
    assert len(out) == 1
    assert out[0][2] == 2


def test_collapsed_row_says_it_was_sent_twice():
    s, pct, copies = ptr.collapse([(sig(), 8.45), (sig(), 8.45)])[0]
    assert "в 2 каналах" in ptr._row(s, pct, copies)


def test_a_single_trade_carries_no_note():
    s, pct, copies = ptr.collapse([(sig(), 8.45)])[0]
    assert "каналах" not in ptr._row(s, pct, copies)


def test_the_same_setup_reposted_later_stays_two_rows():
    """A source that legitimately re-posts a setup days later must not be
    silently merged — that would hide trades, which is the opposite error."""
    later = sig(closed=T0 + timedelta(days=3))
    assert len(ptr.collapse([(sig(), 8.45), (later, 8.45)])) == 2


def test_different_direction_is_not_a_duplicate():
    assert len(ptr.collapse([(sig(action="buy"), 1.0),
                             (sig(action="sell"), 1.0)])) == 2


def test_opposite_outcomes_are_not_merged():
    """Same entry, one hit the target and one the stop — two real trades."""
    assert len(ptr.collapse([(sig(status="closed_tp"), 8.45),
                             (sig(status="closed_sl"), -1.2)])) == 2


def test_order_is_newest_first():
    old = sig(ticker="HBAN", closed=T0 - timedelta(days=30))
    out = ptr.collapse([(old, -4.13), (sig(), 8.45)])
    assert [t[0].ticker for t in out] == ["CVX", "HBAN"]


# ═══════════════════════════════════════════════════════════════════════
# How a row reads
# ═══════════════════════════════════════════════════════════════════════

def test_a_target_nearer_than_the_stop_is_flagged():
    """+0.1% against 1% of risk is not a win. Three such exits were ticked as
    wins in the briefing of 2026-11-30."""
    s = sig(entry=1.30947, tp=1.308014, sl=1.322565, action="sell")
    assert "R:R 0.11" in ptr._row(s, 0.11)


def test_sound_geometry_is_not_flagged():
    assert "R:R" not in ptr._row(sig(), 8.45)


def test_missing_levels_are_not_accused():
    assert "R:R" not in ptr._row(sig(tp=None, sl=None), 1.0)


@pytest.mark.parametrize("pct,icon", [(8.45, "✅"), (-4.13, "🔻")])
def test_icons_follow_the_result_not_the_status(pct, icon):
    assert ptr._row(sig(), pct).startswith(icon)


# ═══════════════════════════════════════════════════════════════════════
# Splitting
# ═══════════════════════════════════════════════════════════════════════

def test_the_chunk_limit_leaves_room_under_telegram_s_cap():
    """4096 is the hard limit; a message built right up to it and then given a
    continuation header is rejected whole, and the only trace is one line in a
    log nobody reads."""
    assert ptr.CHUNK_LIMIT < 4096
