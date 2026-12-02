"""The journal posted into the channel, pinned where it would flatter itself.

Built because the site has been answering `402 Payment required` since
2026-11-30 while three broadcasts linked to it. The journal is the evidence
this platform offers; it has to be reachable, and it has to be right.
"""

import importlib.util
import inspect
import json
import sys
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


# ═══════════════════════════════════════════════════════════════════════
# An unattended publisher must not repeat itself
# ═══════════════════════════════════════════════════════════════════════
#
# Run every Monday by the WEF_Journal task. A catch-up run after a missed
# start, a manual run beside a scheduled one, and a quiet week must all end
# the same way: nothing posted twice to subscribers.

def graded(*rows):
    return [(s, p, 1) for s, p in rows]


def test_fingerprint_is_stable_for_the_same_rows():
    a = ptr.fingerprint(graded((sig(), 8.45), (sig(ticker="HBAN"), -4.13)))
    b = ptr.fingerprint(graded((sig(), 8.45), (sig(ticker="HBAN"), -4.13)))
    assert a == b


def test_fingerprint_changes_when_a_trade_is_added():
    base = graded((sig(), 8.45))
    more = base + graded((sig(ticker="HBAN"), -4.13))
    assert ptr.fingerprint(base) != ptr.fingerprint(more)


def test_fingerprint_changes_when_a_result_is_revised():
    """A level corrected after the fact moves a published number; the journal
    has changed and the channel should see it."""
    assert (ptr.fingerprint(graded((sig(), 8.45)))
            != ptr.fingerprint(graded((sig(), 6.10))))


def test_fingerprint_ignores_the_date_it_is_rendered_on():
    """The header carries today's date. If that were an input every run would
    look new, and the skip would never fire."""
    assert "now(" not in inspect.getsource(ptr.fingerprint)


def test_an_unchanged_journal_is_skipped_per_channel():
    state = {}
    ptr.record_sent(state, "-100", "abc", [1])
    assert ptr.chats_to_send(["-100"], state, "abc") == []
    assert ptr.chats_to_send(["-100"], state, "def") == ["-100"]


def test_only_the_channel_that_missed_out_is_retried():
    state = {}
    ptr.record_sent(state, "-100", "abc", [1])        # VIP got it, free did not
    assert ptr.chats_to_send(["-100", "-200"], state, "abc") == ["-200"]


def test_force_overrides_the_skip():
    state = {}
    ptr.record_sent(state, "-100", "abc", [1])
    assert ptr.chats_to_send(["-100"], state, "abc", force=True) == ["-100"]


def test_channel_ids_match_whether_they_arrive_as_int_or_str():
    """Settings may hold the id as an int while JSON keys are always strings."""
    state = {}
    ptr.record_sent(state, -1003914705738, "abc", [458])
    assert ptr.chats_to_send(["-1003914705738"], state, "abc") == []
    assert ptr.chats_to_send([-1003914705738], state, "abc") == []


def test_state_round_trips(tmp_path):
    p = tmp_path / "posted.json"
    state = {}
    ptr.record_sent(state, "-100", "abc", [1, 2])
    ptr.save_state(state, p)
    back = ptr.load_state(p)
    assert back["-100"]["fingerprint"] == "abc"
    assert back["-100"]["message_ids"] == [1, 2]


def test_missing_state_is_empty(tmp_path):
    assert ptr.load_state(tmp_path / "nope.json") == {}


def test_corrupt_state_fails_open_and_says_so(tmp_path, capsys):
    """One repeated post is the cost; refusing to post until someone repairs a
    JSON file would be worse for a job nobody is watching."""
    p = tmp_path / "posted.json"
    p.write_text("{not json", encoding="utf-8")
    assert ptr.load_state(p) == {}
    assert "не читается" in capsys.readouterr().out


def test_state_that_is_not_an_object_is_empty(tmp_path):
    p = tmp_path / "posted.json"
    p.write_text("[1, 2, 3]", encoding="utf-8")
    assert ptr.load_state(p) == {}


def test_save_replaces_atomically_and_leaves_no_temp_files(tmp_path):
    p = tmp_path / "posted.json"
    ptr.save_state({"a": {"fingerprint": "1"}}, p)
    ptr.save_state({"b": {"fingerprint": "2"}}, p)
    assert list(ptr.load_state(p)) == ["b"]
    assert [f.name for f in tmp_path.iterdir()] == ["posted.json"]


# ── main(), driven with a fake journal and a fake Telegram ─────────────

@pytest.fixture
def run(monkeypatch, tmp_path):
    sent = []
    ctl = {"fp": "fp1", "fail": set()}

    async def fake_build():
        return ["📓 journal"], ctl["fp"], 15

    async def fake_send(chat, text):
        if chat in ctl["fail"]:
            return None
        sent.append(chat)
        return 100 + len(sent)

    async def no_sleep(_):
        return None

    state_path = tmp_path / "posted.json"
    monkeypatch.setattr(ptr, "build", fake_build)
    monkeypatch.setattr(ptr, "send", fake_send)
    # The loop sleeps a second between messages; the shim keeps tests instant
    # without patching asyncio.sleep for the whole process.
    monkeypatch.setattr(ptr, "asyncio", SimpleNamespace(sleep=no_sleep))
    monkeypatch.setattr(ptr, "STATE_PATH", state_path)
    monkeypatch.setattr(ptr.settings, "telegram_bot_token", "token", raising=False)
    monkeypatch.setattr(ptr.settings, "telegram_vip_channel_id", "-1", raising=False)
    monkeypatch.setattr(ptr.settings, "telegram_free_channel_id", "-2", raising=False)

    async def go(*flags):
        monkeypatch.setattr(sys, "argv", ["post_track_record.py", *flags])
        return await ptr.main()

    return SimpleNamespace(go=go, sent=sent, ctl=ctl, path=state_path)


@pytest.mark.asyncio
async def test_first_run_posts_to_both_channels_and_remembers_it(run):
    assert await run.go("--send") == 0
    assert run.sent == ["-1", "-2"]
    saved = json.loads(run.path.read_text(encoding="utf-8"))
    assert set(saved) == {"-1", "-2"}
    assert saved["-1"]["fingerprint"] == "fp1"


@pytest.mark.asyncio
async def test_an_unchanged_journal_is_not_posted_again(run):
    await run.go("--send")
    run.sent.clear()
    assert await run.go("--send") == 0
    assert run.sent == []


@pytest.mark.asyncio
async def test_a_changed_journal_is_posted_again(run):
    await run.go("--send")
    run.sent.clear()
    run.ctl["fp"] = "fp2"
    assert await run.go("--send") == 0
    assert run.sent == ["-1", "-2"]


@pytest.mark.asyncio
async def test_a_failure_is_nonzero_and_retries_only_that_channel(run):
    run.ctl["fail"].add("-2")
    assert await run.go("--send") == 1            # for the scheduler to record
    assert run.sent == ["-1"]
    saved = json.loads(run.path.read_text(encoding="utf-8"))
    assert set(saved) == {"-1"}                   # the failed channel is NOT marked

    run.ctl["fail"].clear()
    run.sent.clear()
    assert await run.go("--send") == 0
    assert run.sent == ["-2"]                     # VIP is not sent a second copy


@pytest.mark.asyncio
async def test_force_reposts_an_unchanged_journal(run):
    await run.go("--send")
    run.sent.clear()
    assert await run.go("--send", "--force") == 0
    assert run.sent == ["-1", "-2"]


@pytest.mark.asyncio
async def test_mark_posted_sends_nothing_but_silences_the_next_run(run):
    """For a journal that was already posted by hand before state existed."""
    assert await run.go("--mark-posted") == 0
    assert run.sent == []
    assert await run.go("--send") == 0
    assert run.sent == []


@pytest.mark.asyncio
async def test_vip_only_leaves_the_free_channel_alone(run):
    assert await run.go("--send", "--vip-only") == 0
    assert run.sent == ["-1"]


@pytest.mark.asyncio
async def test_a_dry_run_sends_and_records_nothing(run):
    assert await run.go() == 0
    assert run.sent == []
    assert not run.path.exists()


@pytest.mark.asyncio
async def test_no_token_is_a_failure_the_watchdog_can_see(run, monkeypatch, capsys):
    monkeypatch.setattr(ptr.settings, "telegram_bot_token", "", raising=False)
    assert await run.go("--send") == 1
    assert "FAILED" in capsys.readouterr().out


# ── the real send(), against a fake HTTP client ────────────────────────

class _Resp:
    def __init__(self, payload):
        self._p = payload
        self.text = json.dumps(payload)

    def json(self):
        return self._p


class _Client:
    def __init__(self, payload):
        self.payload = payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None):
        return _Resp(self.payload)


@pytest.mark.asyncio
async def test_send_returns_the_message_id(monkeypatch, capsys):
    monkeypatch.setattr(ptr.httpx, "AsyncClient",
                        lambda **kw: _Client({"ok": True,
                                              "result": {"message_id": 458}}))
    assert await ptr.send("-1", "x") == 458
    assert "message_id=458" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_a_refusal_prints_failed_in_english(monkeypatch, capsys):
    """The watchdog greps content.log for error|failed|exception. A Russian-only
    refusal line would pass it, and a weekly post that never lands would be
    invisible until someone looked at the channel."""
    monkeypatch.setattr(ptr.httpx, "AsyncClient",
                        lambda **kw: _Client({"ok": False,
                                              "description": "bad entities"}))
    assert await ptr.send("-1", "x") is None
    assert "FAILED" in capsys.readouterr().out
