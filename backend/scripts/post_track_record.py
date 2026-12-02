"""Publish the trade journal into the channel itself.

The journal is the one thing this platform offers that its competitors do not,
and since 2026-11-30 it has been unreachable: the host answers
`402 Payment required / DEPLOYMENT_DISABLED`. Three separate broadcasts were
linking to that. The briefing already promises "полный текст публикуем здесь
же, в канале" when the site is down — this is what makes that promise real.

It is not a workaround for a missing record. The row-by-row journal is NOT
gated on MIN_SAMPLE — only the aggregate is — so the 18 closed trades that
exist today are already auditable; what was missing was a way to see them.

Rows come from `track_record._closed_real`, the same function the web page
uses, so the two cannot drift apart. Aggregate figures stay hidden below
MIN_SAMPLE here exactly as they do there.

Usage:
    py -3.13 scripts/post_track_record.py            # print, send nothing
    py -3.13 scripts/post_track_record.py --send     # post to both channels
    py -3.13 scripts/post_track_record.py --send --vip-only
"""

import asyncio
import os
import sys

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from datetime import datetime, timezone

import httpx

from app.config import settings

# Telegram's hard limit is 4096; leave room for the header a continuation
# carries so a long journal splits cleanly instead of being rejected whole.
CHUNK_LIMIT = 3600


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


async def build() -> list[str]:
    """The journal, as one or more messages ready to send."""
    from app.api.track_record import MIN_SAMPLE, _closed_real, _realized_pct
    from app.database import async_session
    from app.models.signal import SignalStatus

    async with async_session() as db:
        # Ungrouped: collapse() below does the grouping itself so the line can
        # say the trade went out in two channels instead of hiding it.
        rows = await _closed_real(db, collapse=False)

    graded = [(s, _realized_pct(s)) for s in rows]
    graded = collapse([(s, p) for s, p in graded if p is not None])

    head = [f"📓 <b>Журнал сделок — {datetime.now(timezone.utc):%d.%m.%Y}</b>", ""]
    if not graded:
        head += ["Закрытых сделок пока нет.",
                 "", "⚠️ Не является инвестиционной рекомендацией."]
        return ["\n".join(head)]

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
    return msgs


async def send(chat: str, text: str) -> bool:
    token = settings.telegram_bot_token
    async with httpx.AsyncClient(timeout=20) as c:
        r = await c.post(f"https://api.telegram.org/bot{token}/sendMessage",
                         json={"chat_id": chat, "text": text,
                               "parse_mode": "HTML",
                               "disable_web_page_preview": True,
                               "disable_notification": True})
    body = r.json()
    ok = body.get("ok")
    # Telegram rejects a malformed entity with the whole message and the only
    # trace is this line; print the reason rather than a bare False. The
    # message id is printed on success so the post can be found, and deleted if
    # it needs to be — there is no undo in this script, and a retry after a
    # partial failure must not re-send to the channel that already has it.
    mid = (body.get("result") or {}).get("message_id")
    print(f"  {chat}: " + (f"отправлено, message_id={mid}" if ok
                           else "ОТКАЗ " + r.text[:160]))
    return bool(ok)


async def main() -> int:
    args = sys.argv[1:]
    msgs = await build()

    if "--send" not in args:
        for i, m in enumerate(msgs, 1):
            print(f"{'=' * 60}\nСООБЩЕНИЕ {i} из {len(msgs)} "
                  f"({len(m)} символов)\n{'=' * 60}\n{m}\n")
        print("Ничего не отправлено. Для отправки добавьте --send")
        return 0

    if not settings.telegram_bot_token:
        print("TELEGRAM_BOT_TOKEN не задан — отправлять нечем.")
        return 1

    chats = [settings.telegram_vip_channel_id]
    if "--vip-only" not in args:
        chats.append(settings.telegram_free_channel_id)

    ok = True
    for chat in [c for c in chats if c]:
        for m in msgs:
            ok = await send(chat, m) and ok
            await asyncio.sleep(1)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
