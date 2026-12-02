"""Publish the trade journal into the channel itself.

The journal is the one thing this platform offers that its competitors do not,
and since 2026-11-30 it has been unreachable: the host answers
`402 Payment required / DEPLOYMENT_DISABLED`. Three separate broadcasts were
linking to that. The briefing already promises "полный текст публикуем здесь
же, в канале" when the site is down — this is what makes that promise real.

It is not a workaround for a missing record. The row-by-row journal is NOT
gated on MIN_SAMPLE — only the aggregate is — so the closed trades that exist
are already auditable; what was missing was a way to see them.

Rows come from `track_record._closed_real`, the same function the web page
uses, so the two cannot drift apart. Aggregate figures stay hidden below
MIN_SAMPLE here exactly as they do there.

Run unattended every Monday by the WEF_Journal task (run_journal.bat). An
unattended publisher to a public channel needs three guards a manual one does
not:

  * it does not repeat itself. Each channel's last post is remembered as a
    fingerprint of the rows it carried; if the journal has not changed, that
    channel is skipped. A catch-up run after a missed start, a manual run beside
    a scheduled one, and a quiet week all end the same way — nothing is posted
    twice.
  * a failure is retried per channel. State is written only after a channel has
    received every message, so a partial failure re-sends to the channel that
    missed out and to nobody else.
  * a failure is visible. The refusal line says FAILED in English as well,
    because the watchdog scans the shared content.log for exactly that word,
    and the exit code is non-zero for the scheduler to record.

Usage:
    py -3.13 scripts/post_track_record.py                # print, send nothing
    py -3.13 scripts/post_track_record.py --send         # post where it changed
    py -3.13 scripts/post_track_record.py --send --vip-only
    py -3.13 scripts/post_track_record.py --send --force # post even if unchanged
    py -3.13 scripts/post_track_record.py --mark-posted  # record the current
                                                         # journal as already
                                                         # sent; sends nothing
"""

import asyncio
import hashlib
import json
import os
import sys
import tempfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timezone

import httpx

from app.config import settings

# Telegram's hard limit is 4096; leave room for the header a continuation
# carries so a long journal splits cleanly instead of being rejected whole.
CHUNK_LIMIT = 3600

# Runtime state, gitignored like feature_post_state.json and onboarding_state.json.
STATE_PATH = Path(__file__).resolve().parents[1] / "track_record_posted.json"


def _rr(s) -> float | None:
    if not (s.entry_price and s.stop_loss and s.take_profit):
        return None
    risk = abs(s.entry_price - s.stop_loss)
    return abs(s.take_profit - s.entry_price) / risk if risk else None


def _row(s, pct: float, copies: int = 1) -> str:
    icon = "✅" if pct > 0 else "🔻"
    when = (s.updated_at or s.created_at)
    date = f"{when:%d.%m}" if when else "—"
    q = _rr(s)
    # A target nearer than the stop is marked, not quietly ticked. Three such
    # exits were published as wins on 2026-11-30 at +0.1% each, against 1% of
    # risk, and read as a 75% hit rate.
    flag = f"  ⚠️ R:R {q:.2f}" if q is not None and q < 1.0 else ""
    dup = f"  <i>(в {copies} каналах)</i>" if copies > 1 else ""
    return f"{icon} {date}  {s.ticker} {s.action.value} → {pct:+.2f}%{flag}{dup}"


def collapse(graded):
    """One market outcome, one line.

    `mark_duplicate_signals` deliberately leaves alone the case where two
    providers published the same setup — per provider that is correct
    bookkeeping, and each really did send it. For a reader it is not: HBAN and
    CVX each appeared twice in this journal with identical entry, levels,
    close and result, because the same publisher posts every idea into two
    separate channels (`beststocksru` and `ricesignal` — two real channels, not
    one channel under two keys; `merge_provider_twins` correctly finds nothing
    to merge). Showing the same trade twice inflates the record by the thing a
    journal exists to rule out.

    Grouped on (ticker, action, entry, outcome, close time) — strict enough
    that a source legitimately re-posting a setup days later stays two rows.
    """
    from app.api.track_record import outcome_key

    seen: dict[tuple, list] = {}
    for s, pct in graded:
        seen.setdefault(outcome_key(s), []).append((s, pct))
    out = []
    for group in seen.values():
        s, pct = group[0]
        out.append((s, pct, len(group)))
    out.sort(key=lambda t: t[0].updated_at or t[0].created_at, reverse=True)
    return out


# ── What was already posted ────────────────────────────────────────────────

def fingerprint(graded) -> str:
    """Identity of the journal's CONTENT, not of the day it was rendered.

    Built from the rows alone. The header carries today's date, which would make
    every run look new and defeat the point: two runs that would post the same
    list of trades must get the same fingerprint, so an unattended job can skip
    instead of re-posting an unchanged journal to subscribers every week.
    """
    body = "\n".join(_row(s, p, copies) for s, p, copies in graded)
    return hashlib.sha1(body.encode("utf-8")).hexdigest()[:16]


def load_state(path: Path | None = None) -> dict:
    """Per-channel record of the last post. Unreadable means empty.

    Failing open is deliberate and the cost is known: a corrupt file can cause
    one repeated post. Refusing to post until someone repairs a JSON file would
    be the worse failure for a job nobody is watching.
    """
    path = Path(path) if path else STATE_PATH
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception as exc:
        print(f"  (состояние {path.name} не читается: {exc}) — "
              f"считаю, что ничего не отправлялось")
        return {}


def save_state(state: dict, path: Path | None = None) -> None:
    """Atomic: a half-written state file reads as empty and re-sends."""
    path = Path(path) if path else STATE_PATH
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def chats_to_send(chats, state: dict, fp: str, force: bool = False) -> list:
    """Channels whose last post differs from the journal as it is now."""
    return [c for c in chats
            if force or (state.get(str(c)) or {}).get("fingerprint") != fp]


def record_sent(state: dict, chat, fp: str, message_ids, now=None) -> None:
    state[str(chat)] = {
        "fingerprint": fp,
        "posted_at": (now or datetime.now(timezone.utc)).isoformat(),
        "message_ids": list(message_ids),
    }


# ── The journal ────────────────────────────────────────────────────────────

async def build() -> tuple[list[str], str, int]:
    """The journal as messages ready to send, its fingerprint, and its size."""
    from app.api.track_record import MIN_SAMPLE, _closed_real, _realized_pct
    from app.database import async_session

    async with async_session() as db:
        # Ungrouped: collapse() below does the grouping itself so the line can
        # say the trade went out in two channels instead of hiding it.
        rows = await _closed_real(db, collapse=False)

    graded = [(s, _realized_pct(s)) for s in rows]
    graded = collapse([(s, p) for s, p in graded if p is not None])
    fp = fingerprint(graded)

    head = [f"📓 <b>Журнал сделок — {datetime.now(timezone.utc):%d.%m.%Y}</b>", ""]
    if not graded:
        head += ["Закрытых сделок пока нет.",
                 "", "⚠️ Не является инвестиционной рекомендацией."]
        return ["\n".join(head)], fp, 0

    wins = [p for _, p, _ in graded if p > 0]
    total = len(graded)
    head += [f"Все закрытые сигналы, которые выходили в канал — "
             f"и прибыльные, и убыточные. Всего: <b>{total}</b>.", ""]

    if total >= MIN_SAMPLE:
        net = sum(p for _, p, _ in graded)
        head += [f"Точность: <b>{len(wins)}/{total}</b> "
                 f"({len(wins) / total * 100:.0f}%)",
                 f"Сумма результатов: <b>{net:+.2f}%</b>", ""]
    else:
        # The same floor the web page applies. Publishing a win rate off 18
        # trades would be a number with no meaning behind it.
        head += [f"<i>Сводную точность и доходность публикуем от "
                 f"{MIN_SAMPLE} закрытых сделок — на {total} это ещё шум. "
                 f"Построчный список ниже можно проверить целиком.</i>", ""]

    tail = ["", "⚠️ Не является инвестиционной рекомендацией.",
            "#журнал #WinExtraFlow"]

    msgs, buf = [], list(head)
    size = sum(len(x) + 1 for x in buf)
    for s, p, copies in graded:
        line = _row(s, p, copies)
        if size + len(line) + 1 > CHUNK_LIMIT:
            msgs.append("\n".join(buf))
            buf = [f"📓 <b>Журнал сделок — продолжение {len(msgs) + 1}</b>", ""]
            size = sum(len(x) + 1 for x in buf)
        buf.append(line)
        size += len(line) + 1
    buf += tail
    msgs.append("\n".join(buf))
    return msgs, fp, total


async def send(chat: str, text: str) -> int | None:
    """Post one message. Returns its id, or None when Telegram refused."""
    token = settings.telegram_bot_token
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(f"https://api.telegram.org/bot{token}/sendMessage",
                         json={"chat_id": chat, "text": text,
                               "parse_mode": "HTML",
                               "disable_web_page_preview": True,
                               "disable_notification": True})
    try:
        body = r.json()
    except Exception:
        body = {}
    # Telegram rejects a malformed entity with the whole message and the only
    # trace is this line; print the reason rather than a bare False. FAILED is
    # in English on purpose: the watchdog greps content.log for it. The message
    # id is printed on success so the post can be found, and deleted if it needs
    # to be — there is no undo in this script.
    if body.get("ok"):
        mid = (body.get("result") or {}).get("message_id")
        print(f"  {chat}: отправлено, message_id={mid}")
        return mid
    print(f"  {chat}: ОТКАЗ (FAILED) {r.text[:160]}")
    return None


async def main() -> int:
    args = sys.argv[1:]
    msgs, fp, total = await build()
    force = "--force" in args

    chats = [c for c in (settings.telegram_vip_channel_id,
                         None if "--vip-only" in args
                         else settings.telegram_free_channel_id) if c]
    state = load_state()

    if "--mark-posted" in args:
        for chat in chats:
            record_sent(state, chat, fp, [])
        save_state(state)
        print(f"Отмечено как уже отправленное: каналов {len(chats)}, "
              f"сделок в журнале {total}, отпечаток {fp}. Ничего не отправлено.")
        return 0

    if "--send" not in args:
        for i, m in enumerate(msgs, 1):
            print(f"{'=' * 60}\nСООБЩЕНИЕ {i} из {len(msgs)} "
                  f"({len(m)} символов)\n{'=' * 60}\n{m}\n")
        for chat in chats:
            last = state.get(str(chat)) or {}
            if last.get("fingerprint") == fp:
                print(f"  {chat}: уже отправлено {str(last.get('posted_at'))[:16]}, "
                      f"без изменений — повторно не пойдёт")
            else:
                print(f"  {chat}: отправится")
        print("Ничего не отправлено. Для отправки добавьте --send")
        return 0

    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    print(f"=== post_track_record {stamp}: сделок в журнале {total}, "
          f"отпечаток {fp} ===")

    if not settings.telegram_bot_token:
        print("TELEGRAM_BOT_TOKEN не задан — отправлять нечем. FAILED")
        return 1

    todo = chats_to_send(chats, state, fp, force)
    for chat in chats:
        if chat not in todo:
            last = state.get(str(chat)) or {}
            print(f"  {chat}: журнал без изменений с "
                  f"{str(last.get('posted_at'))[:16]} — не отправляю")

    ok = True
    for chat in todo:
        ids = []
        for m in msgs:
            mid = await send(chat, m)
            if mid is None:
                break
            ids.append(mid)
            await asyncio.sleep(1)
        if len(ids) < len(msgs):
            # State stays as it was: the next run retries this channel, and
            # only this channel.
            ok = False
            continue
        record_sent(state, chat, fp, ids)
        save_state(state)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
