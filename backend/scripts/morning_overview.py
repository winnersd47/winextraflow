"""Morning briefing -> VIP and free channels (different text for each).

What changed and why:

* The two channels used to get the identical message, including the line
  "Сигналы с WEF 70%+ — только в VIP" — which was sent TO VIP subscribers,
  telling them the good signals are in the channel they are already reading.
* "WEF 70%+" stopped being true. VIP exclusivity is now `wef >= free_teaser_max_wef`
  OR the top (100 - free_teaser_percentile)% of recent scores, because the absolute
  70 alone covered ~6% of signals and made the promise nearly empty.
* The regime line published a verdict at 24% confidence as a headline. Worse, the
  regime is derived from the platform's own signal flow (regime_detector reads the
  Signal table), not from market data — so in a post about the market it read as a
  claim about the market. It is now labelled for what it is and hidden below a
  confidence floor.
* Percentages had no timeframe. Binance change_pct is a rolling 24h figure; MOEX has
  no change field at all, so it is computed from the session open. Different
  metrics, labelled differently rather than blended.
* Nothing in the briefing could be acted on or checked: no signals, no results, no
  link to the record. It now leads with yesterday's closures and the demo accounts,
  which are facts rather than opinions.

Usage: python scripts/morning_overview.py [--dry]
"""
import asyncio, os, sys
sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from datetime import datetime, timedelta, timezone

import httpx
from sqlalchemy import select

from app.config import settings
from app.services.live_price import get_live_price
from app.services.signal_chart import PLATFORM_ACCESS_NOTE, PLATFORM_URL

# Below this the regime detector is guessing; publishing the guess as a heading is
# how noise gets presented as insight.
MIN_REGIME_CONFIDENCE = 0.40

MOEX_WATCH = ["SBER", "GAZP", "LKOH"]


async def _fear_greed():
    try:
        async with httpx.AsyncClient(timeout=10) as c:
            r = await c.get("https://api.alternative.me/fng/")
            d = r.json()["data"][0]
            return int(d["value"]), d["value_classification"]
    except Exception:
        return None, None


def _num(v: float, dec: int = 0, signed: bool = False) -> str:
    """Thin space between digit groups — applied to the number only, so it cannot
    eat the punctuation of the surrounding sentence (it did, twice)."""
    s = f"{v:+,.{dec}f}" if signed else f"{v:,.{dec}f}"
    return s.replace(",", " ")


def _fmt(p: dict | None, cur: str = "", window: str = "") -> str:
    """Price with an explicitly labelled change window, or н/д."""
    if not p or not p.get("price"):
        return "н/д"
    ch = p.get("change_pct")
    if ch is None and p.get("open"):
        # MOEX ISS returns no change field — derive it from the session open, and
        # say so, because it is not the same metric as Binance's rolling 24h.
        ch = (p["price"] - p["open"]) / p["open"] * 100
        window = window or "с откр."
    chs = ""
    if ch is not None:
        # Round before formatting, so a -0.04% move does not print as "-0.0%".
        ch = 0.0 if abs(round(ch, 1)) < 0.05 else ch
        chs = f" ({_num(ch, 1, signed=True)}%{' ' + window if window else ''})"
    return f"{_num(p['price'], 2)}{cur}{chs}"


async def _url_alive(url: str) -> bool:
    """Is this link worth putting in front of subscribers right now?

    On 2026-11-30 the briefing advertised the trade journal twice while the
    host answered `402 Payment required / DEPLOYMENT_DISABLED`. A post that
    promises "every trade, including the losing ones" and links to a billing
    error does more damage than one that promises nothing.
    """
    try:
        async with httpx.AsyncClient(timeout=10, follow_redirects=True) as c:
            r = await c.get(url, headers={"User-Agent": "WinExtraFlow/1.0"})
            return r.status_code == 200
    except Exception as e:
        print(f"(track record unreachable: {type(e).__name__})")
        return False


def _rr(s) -> float | None:
    """Reward over risk as the signal was published."""
    if not (s.entry_price and s.stop_loss and s.take_profit):
        return None
    risk = abs(s.entry_price - s.stop_loss)
    return abs(s.take_profit - s.entry_price) / risk if risk else None


async def gather() -> dict:
    """Everything both briefings draw on. No formatting here."""
    from app.api.track_record import MIN_SAMPLE, group_outcomes
    from app.database import async_session
    from app.models.paper import PaperAccount
    from app.models.signal import Signal, SignalStatus
    from app.services.paper_trading import account_stats
    from app.services.signal_quality import (is_seed_signal, not_excluded,
                                             was_published)

    out: dict = {"min_sample": MIN_SAMPLE}
    out["btc"] = await get_live_price("BTCUSDT")
    out["eth"] = await get_live_price("ETHUSDT")
    out["moex"] = {t: await get_live_price(t) for t in MOEX_WATCH}
    out["fg_val"], out["fg_cls"] = await _fear_greed()
    out["site_up"] = await _url_alive(f"{PLATFORM_URL}/track-record")

    day_ago = datetime.now(timezone.utc) - timedelta(hours=24)
    async with async_session() as db:
        rows = (await db.execute(select(Signal))).scalars().all()
        real = [s for s in rows if not is_seed_signal(s)]
        out["active"] = sum(1 for s in real if s.status == SignalStatus.ACTIVE)

        # The results block counts only what the channel actually SENT, which
        # is the definition track_record.py already uses — `was_published()`
        # plus `not_excluded()`. This script used the raw status instead, and
        # the two disagreed in public: on 2026-11-30 the briefing reported
        # four closures, three of them ticked as wins, and not one of the five
        # had ever been published. The same mistake was found and fixed on the
        # track-record page months earlier; it survived here because the two
        # read the table separately.
        pub = (await db.execute(
            select(Signal).where(not_excluded(), was_published())
        )).scalars().all()
        pub_real = [s for s in pub if not is_seed_signal(s)]
        closed = [s for s in pub_real if s.status in (SignalStatus.CLOSED_TP,
                                                      SignalStatus.CLOSED_SL)]
        # One row per market outcome, the same rule the track-record page
        # applies. The same publisher posts each idea into two channels, so
        # HBAN and CVX were each counted twice: "18 of 30" was really 15.
        closed = [g[0] for g in group_outcomes(closed)]
        out["closed_total"] = len(closed)

        def _recent(xs):
            return [s for s in xs if s.updated_at
                    and s.updated_at.replace(tzinfo=timezone.utc) >= day_ago]

        out["closed_24h"] = [
            {"ticker": s.ticker,
             "won": s.status == SignalStatus.CLOSED_TP,
             "pct": s.profit_pct,
             "rr": _rr(s)}
            for s in _recent(closed)
        ]
        # Not published, but worth knowing about when running this by hand: a
        # day where everything closed unsent means the broadcast path is down.
        out["unsent_24h"] = len(_recent(
            [s for s in real if s.status in (SignalStatus.CLOSED_TP,
                                             SignalStatus.CLOSED_SL)]
        )) - len(out["closed_24h"])
        out["new_24h"] = sum(1 for s in real
                             if s.created_at and
                             s.created_at.replace(tzinfo=timezone.utc) >= day_ago)

        try:
            from app.services.quant.regime import regime_detector
            st = await regime_detector.detect(db)
            out["regime"] = (st.regime.value if hasattr(st.regime, "value")
                             else str(st.regime))
            out["regime_conf"] = st.confidence
        except Exception as e:
            print(f"(regime skipped: {e})")
            out["regime"], out["regime_conf"] = None, 0.0

        from app.services.paper_trading import platform_accounts
        accounts = (await db.execute(platform_accounts(select(PaperAccount)))).scalars().all()
        out["paper"] = [await account_stats(db, a) for a in accounts]
    return out


def market_block(d: dict) -> list[str]:
    lines = ["<b>Крипто:</b>",
             f"  ₿ BTC: {_fmt(d['btc'], window='за 24ч')}",
             f"  Ξ ETH: {_fmt(d['eth'], window='за 24ч')}"]
    if d["fg_val"] is not None:
        v = d["fg_val"]
        emoji = "😱" if v < 25 else "😟" if v < 45 else "😐" if v < 55 else "🙂" if v < 75 else "🤑"
        lines.append(f"  {emoji} Индекс страха и жадности: {v} ({d['fg_cls']})")

    lines += ["", "<b>MOEX:</b>"]
    for t in MOEX_WATCH:
        lines.append(f"  🇷🇺 {t}: {_fmt(d['moex'].get(t), ' ₽')}")
    return lines


def flow_block(d: dict) -> list[str]:
    """The regime, honestly labelled — and only when it means something."""
    names = {
        "trending_up": "преобладают покупки",
        "trending_down": "преобладают продажи",
        "ranging": "разнонаправленный",
        "high_volatility": "широкие стопы, размер позиции меньше",
        "low_volatility": "узкие стопы, точность входа важнее",
        "breakout": "много пробойных сетапов",
        "unknown": "не определён",
    }
    if not d["regime"] or d["regime_conf"] < MIN_REGIME_CONFIDENCE:
        return []
    return ["", "<b>Поток сигналов платформы:</b>",
            f"  🧭 {names.get(d['regime'], d['regime'])}",
            f"  Уверенность оценки: {d['regime_conf']:.0%}",
            "  <i>Считается по нашему потоку сигналов, не по рынку.</i>"]


def results_block(d: dict) -> list[str]:
    """Yesterday's closures — wins and losses, because only both are informative.

    Two things this must not do, both of which it did on 2026-11-30.

    It must not print a column of ticks with no total. That post showed three
    ✅ at +0.1% beside one 🔻 at -0.7% — which reads as three wins against one
    loss, 75% accuracy, while the day was actually DOWN 0.34%. The sum goes in.

    And it must not tick a trade whose target sat nearer than its stop. Those
    three GBPUSD exits had reward-to-risk of 0.11: 131 points of risk for 15
    points of gain, a "target" that almost any wobble reaches. That is not a
    win, it is the broken level arithmetic coming back as good news, and it
    gets marked where a reader can see it.
    """
    if not d["closed_24h"]:
        return ["", "<b>За сутки:</b>",
                f"  Закрытых сделок нет. Активных сигналов: {d['active']}, "
                f"новых за сутки: {d['new_24h']}."]
    lines = ["", "<b>Закрыто за сутки:</b>"]
    net, counted = 0.0, 0
    poor = 0
    for c in d["closed_24h"]:
        icon = "✅" if c["won"] else "🔻"
        pct = f"{c['pct']:+.1f}%" if c["pct"] is not None else "—"
        mark = ""
        if c.get("rr") is not None and c["rr"] < 1.0:
            mark = f"  <i>(цель ближе стопа, R:R {c['rr']:.2f})</i>"
            poor += 1
        if c["pct"] is not None:
            net += c["pct"]
            counted += 1
        lines.append(f"  {icon} {c['ticker']} {pct}{mark}")
    if counted:
        lines.append(f"  <b>Итого за сутки: {net:+.2f}%</b> по {counted} сделкам")
    if poor:
        lines.append(f"  <i>У {poor} из них цель была ближе стопа — такой плюс "
                     f"не окупает риск. Разбираем.</i>")
    lines.append(f"  Активных сигналов: {d['active']}, новых за сутки: {d['new_24h']}")
    return lines


def record_block(d: dict) -> list[str]:
    """The platform's own measured record. The differentiator, so it goes in."""
    lines = ["", "<b>Наш собственный счёт:</b>"]
    # Below MIN_SAMPLE the money figure is withheld along with the percentage.
    #
    # It used to print "P&L +9 506 ₽" and then, on the very next line, "доходность
    # публикуем от 30 сделок". On a 100 000 ₽ account those are the same number
    # said twice — +9.5% — so the disclaimer was contradicted by the line above
    # it. Withholding one and publishing the other is not caution, it is the
    # appearance of caution.
    enough = d["closed_total"] >= d["min_sample"]
    for p in d["paper"][:3]:
        sym = "₽" if p["currency"] == "RUB" else "$"
        # "P&amp;L", not "P&L": this post is sent with parse_mode=HTML, where a
        # bare & is the start of an entity. Telegram rejected the entire VIP
        # digest with "can't parse entities" — the script printed a failure line
        # and the cron moved on, so the post simply stopped appearing.
        tail = (f", P&amp;L {_num(p['pnl_money'], signed=True)} {sym}"
                if enough else "")
        lines.append(f"  • {p['account']}: открыто {p['open_trades']}, "
                     f"закрыто {p['closed_trades']}{tail}")
    if not enough:
        lines.append(f"  <i>Измеренных сделок {d['closed_total']} из "
                     f"{d['min_sample']} — ни доходность, ни P&amp;L не "
                     f"публикуем: на такой выборке это не результат.</i>")
    lines += record_link(d, "📓 Журнал сделок")
    return lines


def record_link(d: dict, label: str) -> list[str]:
    """The journal link, or an honest substitute while the site is down."""
    if d.get("site_up"):
        return [f"  {label}: {PLATFORM_URL}/track-record"]
    return [f"  {label}: сайт временно недоступен, журнал публикуем "
            f"здесь же в канале."]


def footer(d: dict) -> list[str]:
    """Closing lines. The access note is dropped when the site is down,
    because `record_link` has just said the same thing one line above and
    saying it twice reads as padding."""
    tail = ["", "⚠️ Не является инвестиционной рекомендацией.",
            "#обзор #WinExtraFlow"]
    if d.get("site_up"):
        return ["", f"<i>{PLATFORM_ACCESS_NOTE}</i>"] + tail
    return tail


def build_vip(d: dict) -> str:
    head = f"☀️ <b>Утренний обзор — {datetime.now(timezone.utc):%d.%m.%Y}</b>"
    lines = [head, ""] + market_block(d) + flow_block(d) + results_block(d) \
        + record_block(d) + footer(d)
    return "\n".join(lines)


def build_free(d: dict) -> str:
    """Free channel: the same facts, plus what VIP actually gets — stated correctly."""
    head = f"☀️ <b>Утренний обзор — {datetime.now(timezone.utc):%d.%m.%Y}</b>"
    lines = [head, ""] + market_block(d) + results_block(d)
    lines += ["", "<b>Что в VIP:</b>",
              f"  💎 Точки входа, цели и стопы по каждому сигналу",
              f"  💎 Сильнейшие сигналы — верхние "
              f"{100 - settings.free_teaser_percentile}% по WEF Score "
              f"(и всё от {settings.free_teaser_max_wef}%) — публикуются только там"]
    lines += record_link(d, "📓 Журнал всех сделок, включая убыточные")
    lines += footer(d)
    return "\n".join(lines)


def preflight(d: dict) -> list[str]:
    """What is wrong with today's briefing, in the operator's log.

    Every item here already had a tidy rendering in the post: a missing price
    prints "н/д", a dead link prints as a link, a closure nobody received
    prints as a result. The digest went out looking finished while the whole
    MOEX block was a proxy certificate error. Silence is the failure mode this
    project keeps paying for, so the failures get named before the send.
    """
    bad = []
    if not d["btc"] or not d["eth"]:
        bad.append("КРИПТО: нет цены — проверьте Binance/Bybit/MEXC")
    missing = [t for t in MOEX_WATCH if not (d["moex"].get(t) or {}).get("price")]
    if missing:
        bad.append(f"MOEX: нет цен по {', '.join(missing)}. Если пусто всё — "
                   f"это обычно TLS за корпоративным прокси, а не биржа; "
                   f"см. app/__init__.py")
    if d["fg_val"] is None:
        bad.append("Индекс страха и жадности недоступен — строка не выйдет")
    if not d.get("site_up"):
        bad.append(f"САЙТ НЕДОСТУПЕН: {PLATFORM_URL}/track-record не отдаёт 200. "
                   f"Ссылка в пост не пойдёт")
    if d.get("unsent_24h"):
        bad.append(f"{d['unsent_24h']} сделок закрылись за сутки, но в канал "
                   f"не отправлялись — в результаты не вошли. Если это не "
                   f"ожидалось, не работает рассылка сигналов")
    poor = [c for c in d["closed_24h"]
            if c.get("rr") is not None and c["rr"] < 1.0]
    if poor:
        bad.append(f"{len(poor)} закрытых сделок с целью ближе стопа — "
                   f"проверьте signal_levels в ЗАПУЩЕННОМ mt5_server.py")
    return bad


async def main():
    dry = "--dry" in sys.argv
    d = await gather()

    problems = preflight(d)
    if problems:
        print("─" * 60)
        print("ПРОВЕРКА ПЕРЕД ОТПРАВКОЙ — есть замечания:")
        for p in problems:
            print(f"  ! {p}")
        print("─" * 60)
    else:
        print("Проверка перед отправкой: замечаний нет.")

    vip_text, free_text = build_vip(d), build_free(d)

    if dry or not settings.telegram_bot_token:
        print("=" * 60 + "\nVIP\n" + "=" * 60 + f"\n{vip_text}\n")
        print("=" * 60 + "\nОБЩИЙ КАНАЛ\n" + "=" * 60 + f"\n{free_text}")
        return

    token = settings.telegram_bot_token
    for chat, text in ((settings.telegram_vip_channel_id, vip_text),
                       (settings.telegram_free_channel_id, free_text)):
        if not chat:
            continue
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.post(f"https://api.telegram.org/bot{token}/sendMessage",
                             json={"chat_id": chat, "text": text,
                                   "parse_mode": "HTML",
                                   "disable_notification": True})
        print(f"{chat}: {'Sent' if r.json().get('ok') else 'Failed: ' + r.text[:120]}")
        await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
