"""The morning briefing, pinned where it misled subscribers.

The post of 2026-11-30 went out with four closures — three ticked as wins —
none of which had ever been sent to a channel, a whole MOEX block reading
"н/д" while the exchange was answering, and two links to a host returning
"402 Payment required". Every one of those rendered as a finished-looking
post. These tests make each of them a failure instead.
"""

import importlib.util
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[1] / "scripts" / "morning_overview.py"
_spec = importlib.util.spec_from_file_location("morning_overview", _PATH)
mo = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mo)


def base(**over):
    """A briefing with nothing wrong, so each test breaks exactly one thing."""
    d = {
        "min_sample": 30,
        "btc": {"price": 60000.0, "change_pct": 1.0},
        "eth": {"price": 1700.0, "change_pct": 1.0},
        "moex": {t: {"price": 100.0, "open": 100.0} for t in mo.MOEX_WATCH},
        "fg_val": 19, "fg_cls": "Extreme Fear",
        "site_up": True,
        "active": 46, "new_24h": 13, "unsent_24h": 0,
        "closed_total": 40, "closed_24h": [],
        "regime": None, "regime_conf": 0.0,
        "paper": [],
    }
    d.update(over)
    return d


def closed(ticker="GBPUSD", won=True, pct=0.1, rr=2.0):
    return {"ticker": ticker, "won": won, "pct": pct, "rr": rr}


# ═══════════════════════════════════════════════════════════════════════
# The results block
# ═══════════════════════════════════════════════════════════════════════

def test_a_day_of_ticks_still_shows_its_total():
    """Three +0.1% wins beside one -0.7% loss reads as 75% accuracy. The day
    was down 0.34%, and that number was nowhere in the post."""
    d = base(closed_24h=[closed(pct=0.111), closed(pct=0.105),
                         closed(pct=0.107),
                         closed("XAUUSD", won=False, pct=-0.678)])
    text = "\n".join(mo.results_block(d))
    assert "Итого за сутки: -0.36%" in text


def test_a_target_nearer_than_the_stop_is_marked():
    """Reward-to-risk of 0.11 is 131 points of risk for 15 of gain. Ticking
    that as a win launders broken level arithmetic into good news."""
    d = base(closed_24h=[closed(rr=0.11)])
    text = "\n".join(mo.results_block(d))
    assert "R:R 0.11" in text
    assert "цель ближе стопа" in text


def test_a_sound_trade_carries_no_warning():
    text = "\n".join(mo.results_block(base(closed_24h=[closed(rr=2.0)])))
    assert "цель ближе стопа" not in text


def test_missing_rr_is_not_treated_as_bad():
    """An older row without levels must not be accused of anything."""
    text = "\n".join(mo.results_block(base(closed_24h=[closed(rr=None)])))
    assert "цель ближе стопа" not in text
    assert "Итого за сутки" in text


def test_no_closures_says_so_plainly():
    text = "\n".join(mo.results_block(base(closed_24h=[])))
    assert "Закрытых сделок нет" in text
    assert "Итого за сутки" not in text


def test_a_result_without_a_percent_is_not_counted_as_zero():
    d = base(closed_24h=[closed(pct=None), closed(pct=1.0)])
    text = "\n".join(mo.results_block(d))
    assert "по 1 сделкам" in text


# ═══════════════════════════════════════════════════════════════════════
# The journal link
# ═══════════════════════════════════════════════════════════════════════

def test_link_is_published_when_the_site_answers():
    assert "/track-record" in "\n".join(mo.record_link(base(), "📓"))


def test_link_is_withheld_when_the_site_is_down():
    """402 Payment required under a promise of "every trade, including the
    losing ones" costs more trust than making no promise."""
    out = "\n".join(mo.record_link(base(site_up=False), "📓"))
    assert "track-record" not in out
    assert "недоступен" in out


def test_both_channels_drop_the_link_together():
    d = base(site_up=False)
    for text in (mo.build_vip(d), mo.build_free(d)):
        assert "/track-record" not in text


def test_the_access_note_is_not_repeated_under_a_down_site():
    """record_link already says the journal is posted in-channel; the standing
    note says the same thing one line later."""
    d = base(site_up=False)
    assert mo.PLATFORM_ACCESS_NOTE not in mo.build_free(d)
    assert mo.PLATFORM_ACCESS_NOTE in mo.build_free(base(site_up=True))


# ═══════════════════════════════════════════════════════════════════════
# Preflight — the failures that used to render as a finished post
# ═══════════════════════════════════════════════════════════════════════

def test_clean_briefing_has_no_complaints():
    assert mo.preflight(base()) == []


def test_missing_moex_prices_are_reported():
    d = base(moex={t: None for t in mo.MOEX_WATCH})
    msg = " ".join(mo.preflight(d))
    assert "MOEX" in msg
    # The cause that actually produced it, named where someone will read it.
    assert "TLS" in msg


def test_unsent_closures_are_reported():
    """A day where everything closed unsent means the broadcast path is down,
    and the post will quietly say "Закрытых сделок нет"."""
    msg = " ".join(mo.preflight(base(unsent_24h=5)))
    assert "не отправлялись" in msg


def test_down_site_is_reported():
    assert any("САЙТ НЕДОСТУПЕН" in p for p in mo.preflight(base(site_up=False)))


def test_poor_geometry_is_reported():
    msg = " ".join(mo.preflight(base(closed_24h=[closed(rr=0.11)])))
    assert "цель" in msg or "mt5_server" in msg


def test_missing_crypto_is_reported():
    assert any("КРИПТО" in p for p in mo.preflight(base(btc=None)))


# ═══════════════════════════════════════════════════════════════════════
# Formatting that has broken a send before
# ═══════════════════════════════════════════════════════════════════════

def test_ampersand_is_escaped_for_html_parse_mode():
    """A bare & opens an entity. Telegram rejected the whole VIP digest with
    "can't parse entities", the script printed one line, and the post simply
    stopped appearing."""
    d = base(closed_total=40,
             paper=[{"account": "Основной 100k", "currency": "RUB",
                     "open_trades": 1, "closed_trades": 2, "pnl_money": 10.0}])
    text = "\n".join(mo.record_block(d))
    assert "P&amp;L" in text
    assert "P&L" not in text.replace("P&amp;L", "")


# ═══════════════════════════════════════════════════════════════════════
# The account block
# ═══════════════════════════════════════════════════════════════════════

ACCOUNT = [{"account": "Основной 100k", "currency": "RUB",
            "open_trades": 18, "closed_trades": 33, "pnl_money": 9506.0}]


def test_money_is_withheld_on_a_small_sample_too():
    """It printed "P&L +9 506 ₽" and then "доходность публикуем от 30". On a
    100 000 ₽ account that is +9.5% said twice — the disclaimer was
    contradicted by the line above it."""
    text = "\n".join(mo.record_block(base(closed_total=18, paper=ACCOUNT)))
    assert "9 506" not in text
    assert "ни доходность, ни P&amp;L" in text


def test_money_is_published_once_the_sample_is_there():
    text = "\n".join(mo.record_block(base(closed_total=40, paper=ACCOUNT)))
    assert "+9 506" in text
    assert "не публикуем" not in text


def test_trade_counts_stay_visible_on_a_small_sample():
    """Withholding the result is caution; withholding how many trades there
    were would hide how thin the record is."""
    text = "\n".join(mo.record_block(base(closed_total=18, paper=ACCOUNT)))
    assert "закрыто 33" in text
    assert "18 из 30" in text


def test_thin_space_does_not_eat_sentence_punctuation():
    assert mo._num(1234567.0) == "1 234 567"
    assert mo._num(-1234.5, 1, signed=True) == "-1 234.5"


def test_tiny_moves_do_not_print_as_minus_zero():
    assert "-0.0%" not in mo._fmt({"price": 1.0, "change_pct": -0.04})
