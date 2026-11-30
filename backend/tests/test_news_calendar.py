"""The news gate, pinned at the points where it would fail silently.

Every check here guards something that produces a plausible-looking table when
it is wrong. A timezone off by an hour still blacks out an hour. A direction
map that resolves "Unemployment Rate" through the wrong pattern still trades.
A surprise z-score fitted over the whole sample still prints a tidy sigma — a
very good one, which is the problem.
"""

from datetime import datetime, timezone

import pytest

from app.services import news_calendar as nc


def ev(ts, currency="USD", importance="high", timed=True, event="CPI",
       actual="", forecast="", previous=""):
    return nc.Event(ts=ts, currency=currency, importance=importance, timed=timed,
                    event=event, actual=actual, forecast=forecast,
                    previous=previous)


def utc(y, mo, d, h=0, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc)


# ═══════════════════════════════════════════════════════════════════════
# Reading a published figure
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("raw,expected", [
    ("1.9%", 1.9),
    ("-0.3%", -0.3),
    ("223K", 223_000.0),
    ("1.5B", 1.5e9),
    ("$12.3B", 12.3e9),
    ("4.25", 4.25),
    ("1 234", 1234.0),
    ("1,234.5", 1234.5),
    ("0", 0.0),
])
def test_values_parse(raw, expected):
    assert nc.parse_value(raw) == pytest.approx(expected)


@pytest.mark.parametrize("raw", ["", None, "n/a", "—", "Hike", "  "])
def test_non_numbers_are_none(raw):
    """A release without a figure must not become 0.0 — zero is a real value
    and a false zero is a surprise the size of the whole forecast."""
    assert nc.parse_value(raw) is None


def test_zero_is_not_confused_with_missing():
    assert nc.parse_value("0.0%") == 0.0
    assert nc.parse_value("0.0%") is not None


# ═══════════════════════════════════════════════════════════════════════
# Which way a release reads
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("name,sign", [
    ("CPI y/y", +1),
    ("Core CPI m/m", +1),
    ("Nonfarm Payrolls", +1),
    ("GDP q/q", +1),
    ("Interest Rate Decision", +1),
    ("Retail Sales m/m", +1),
    ("ISM Manufacturing PMI", +1),
    # The ones that run the other way. A sign flip here turns the rule into
    # its own opposite while every count and every sigma stays identical.
    ("Unemployment Rate", -1),
    ("Initial Jobless Claims", -1),
    ("Unemployment Claims", -1),
])
def test_direction_signs(name, sign):
    assert nc.direction_of(name) == sign


@pytest.mark.parametrize("name", [
    "FOMC Member Williams Speaks",
    "Bank Holiday",
    "German Buba President Speaks",
    "Treasury Currency Report",
    "",
])
def test_events_without_a_clear_reading_get_no_sign(name):
    """"If it is clear how the news will land" is exactly this test: an event
    we cannot sign is not traded, however large the move."""
    assert nc.direction_of(name) == 0


def test_longest_pattern_wins():
    """Patterns are matched longest-first, so a short key cannot capture a
    longer event name that means something different."""
    order = nc._DIRECTION_ORDER
    assert order == sorted(order, key=len, reverse=True)
    # "rate" appears in both, and they point opposite ways.
    assert nc.direction_of("Unemployment Rate") == -1
    assert nc.direction_of("Official Bank Rate") == +1


# ═══════════════════════════════════════════════════════════════════════
# Which calendar belongs to which symbol
# ═══════════════════════════════════════════════════════════════════════

@pytest.mark.parametrize("sym,want", [
    ("EURUSD", {"EUR", "USD"}),
    ("USDJPY", {"USD", "JPY"}),
    ("GBPUSD", {"GBP", "USD"}),
    ("USDCHF", {"USD", "CHF"}),
    ("EURUSD.m", {"EUR", "USD"}),      # broker suffixes are common
])
def test_currencies_for_pair(sym, want):
    assert nc.currencies_for(sym) == want


def test_non_forex_symbol_has_no_calendar():
    """Claiming a US release moves SBER would be noise dressed as diligence."""
    assert nc.currencies_for("SBER") == set()


# ═══════════════════════════════════════════════════════════════════════
# Server time
# ═══════════════════════════════════════════════════════════════════════

def test_server_offset_follows_daylight_saving():
    """MetaQuotes-Demo runs EET: UTC+2 in winter, UTC+3 in summer.

    A constant +2 would put every summer window an hour off — long enough to
    miss the release entirely and black out an unrelated stretch instead.
    """
    winter = utc(2026, 1, 15, 12, 0).timestamp()     # 12:00 on the server
    summer = utc(2026, 7, 15, 12, 0).timestamp()
    assert nc.server_to_utc(winter) == utc(2026, 1, 15, 10, 0).timestamp()
    assert nc.server_to_utc(summer) == utc(2026, 7, 15, 9, 0).timestamp()


def test_utc_to_server_is_the_exact_inverse():
    """`copy_ticks_range` reads its arguments as UTC and then compares them
    against stamps that are really server wall clock. Asking for ticks "at
    13:30 UTC" without converting lands two hours from the release and reports
    a flat spread across a print — which is what happened before this existed.
    """
    for month in (1, 7):
        t = utc(2026, month, 15, 13, 30).timestamp()
        assert nc.server_to_utc(nc.utc_to_server(t)) == pytest.approx(t)
        assert nc.utc_to_server(nc.server_to_utc(t)) == pytest.approx(t)


def test_utc_to_server_shifts_the_right_way():
    """A release at 13:30 UTC is 15:30 on an EET server in winter, 16:30 in
    summer. The wrong sign would be a four- or six-hour error, not two."""
    w = nc.server_dt(utc(2026, 1, 15, 13, 30))
    s = nc.server_dt(utc(2026, 7, 15, 13, 30))
    assert (w.hour, w.minute) == (15, 30)
    assert (s.hour, s.minute) == (16, 30)


def test_offset_differs_between_seasons():
    w = utc(2026, 1, 15, 12).timestamp() - nc.server_to_utc(utc(2026, 1, 15, 12).timestamp())
    s = utc(2026, 7, 15, 12).timestamp() - nc.server_to_utc(utc(2026, 7, 15, 12).timestamp())
    assert w == 2 * 3600
    assert s == 3 * 3600


# ═══════════════════════════════════════════════════════════════════════
# Blackout windows
# ═══════════════════════════════════════════════════════════════════════

def test_window_covers_before_and_after():
    e = ev(utc(2026, 3, 10, 13, 30))
    [(lo, hi)] = nc.windows([e], "EURUSD", before_min=30, after_min=60)
    assert lo == utc(2026, 3, 10, 13, 0).timestamp()
    assert hi == utc(2026, 3, 10, 14, 30).timestamp()


def test_overlapping_releases_merge_into_one_window():
    """Two prints ten minutes apart are one stretch of noise, not two. Left
    unmerged, a position spanning both would be counted twice."""
    a = ev(utc(2026, 3, 10, 13, 30))
    b = ev(utc(2026, 3, 10, 13, 40))
    out = nc.windows([a, b], "EURUSD", before_min=30, after_min=60)
    assert len(out) == 1
    assert out[0][1] == utc(2026, 3, 10, 14, 40).timestamp()


def test_unrelated_currency_is_ignored():
    jpy = ev(utc(2026, 3, 10, 13, 30), currency="JPY")
    assert nc.windows([jpy], "EURUSD", 30, 60) == []
    assert nc.windows([jpy], "USDJPY", 30, 60) != []


def test_all_currency_events_hit_every_pair():
    g20 = ev(utc(2026, 3, 10, 13, 30), currency="ALL")
    assert nc.windows([g20], "EURUSD", 30, 60) != []
    assert nc.windows([g20], "USDJPY", 30, 60) != []


def test_all_day_entries_cannot_anchor_a_minute_window():
    """A bank holiday has no clock time; giving it one would invent a window."""
    holiday = ev(utc(2026, 3, 10), timed=False, event="Bank Holiday")
    assert nc.windows([holiday], "EURUSD", 30, 60) == []


def test_medium_importance_only_when_asked():
    m = ev(utc(2026, 3, 10, 13, 30), importance="medium")
    assert nc.windows([m], "EURUSD", 30, 60, importance="high") == []
    assert nc.windows([m], "EURUSD", 30, 60, importance="medium") != []


def test_in_window_boundaries_and_gaps():
    e = ev(utc(2026, 3, 10, 13, 30))
    w = nc.windows([e], "EURUSD", 30, 60)
    assert nc.in_window(utc(2026, 3, 10, 13, 0).timestamp(), w)      # exact start
    assert nc.in_window(utc(2026, 3, 10, 14, 30).timestamp(), w)     # exact end
    assert nc.in_window(utc(2026, 3, 10, 13, 45).timestamp(), w)
    assert not nc.in_window(utc(2026, 3, 10, 12, 59).timestamp(), w)
    assert not nc.in_window(utc(2026, 3, 10, 14, 31).timestamp(), w)


def test_in_window_searches_a_long_list_correctly():
    """The binary search runs once per bar across hundreds of thousands of
    bars; a linear fallback would be right but unusably slow, so the fast path
    is checked against brute force."""
    events = [ev(datetime(2026, 3, 1 + (i % 27), (i * 3) % 24, 0,
                          tzinfo=timezone.utc)) for i in range(50)]
    w = nc.windows(events, "EURUSD", 30, 60)
    for hour in range(0, 24):
        for day in (1, 5, 14, 27):
            t = datetime(2026, 3, day, hour, 15, tzinfo=timezone.utc).timestamp()
            brute = any(lo <= t <= hi for lo, hi in w)
            assert nc.in_window(t, w) == brute


# ═══════════════════════════════════════════════════════════════════════
# Which releases are eligible to be traded
# ═══════════════════════════════════════════════════════════════════════

def test_tradable_requires_sign_forecast_and_actual():
    good = ev(utc(2026, 3, 10, 13, 30), event="CPI y/y",
              actual="3.1%", forecast="2.9%")
    no_forecast = ev(utc(2026, 3, 11, 13, 30), event="CPI y/y", actual="3.1%")
    no_sign = ev(utc(2026, 3, 12, 13, 30), event="FOMC Member Speaks",
                 actual="1", forecast="0")
    medium = ev(utc(2026, 3, 13, 13, 30), event="CPI y/y", importance="medium",
                actual="3.1%", forecast="2.9%")
    untimed = ev(utc(2026, 3, 14), event="CPI y/y", timed=False,
                 actual="3.1%", forecast="2.9%")
    out = nc.tradable([good, no_forecast, no_sign, medium, untimed])
    assert out == [good]


# ═══════════════════════════════════════════════════════════════════════
# Cache
# ═══════════════════════════════════════════════════════════════════════

def test_save_load_round_trip(tmp_path):
    events = [
        ev(utc(2026, 3, 10, 13, 30), event="CPI y/y", actual="3.1%",
           forecast="2.9%", previous="2.8%"),
        ev(utc(2026, 3, 11), currency="EUR", timed=False, event="Bank Holiday"),
    ]
    p = nc.save(events, tmp_path / "cal.csv.gz")
    back = nc.load(p)
    assert len(back) == 2
    assert back[0].ts == events[0].ts
    assert back[0].actual == "3.1%"
    assert back[0].timed is True
    assert back[1].timed is False
    assert back[1].currency == "EUR"


def test_missing_cache_is_empty_not_an_exception(tmp_path):
    """A sweep should report "no calendar", not die halfway through."""
    assert nc.load(tmp_path / "nope.csv.gz") == []


def test_corrupt_cache_is_survivable(tmp_path):
    p = tmp_path / "cal.csv.gz"
    p.write_bytes(b"this is not gzip")
    assert nc.load(p) == []


def test_merge_replaces_a_revised_row():
    """The feed restates past values. A re-download must replace the old row,
    not sit beside it — otherwise one release is two events."""
    old = ev(utc(2026, 3, 10, 13, 30), event="CPI y/y", actual="3.1%",
             previous="2.8%")
    new = ev(utc(2026, 3, 10, 13, 30), event="CPI y/y", actual="3.1%",
             previous="2.7%")
    out = nc.merge([old], [new])
    assert len(out) == 1
    assert out[0].previous == "2.7%"


def test_merge_keeps_distinct_events_at_the_same_instant():
    a = ev(utc(2026, 3, 10, 13, 30), event="CPI y/y")
    b = ev(utc(2026, 3, 10, 13, 30), event="Retail Sales m/m")
    c = ev(utc(2026, 3, 10, 13, 30), currency="EUR", event="CPI y/y")
    assert len(nc.merge([a, b, c])) == 3


# ═══════════════════════════════════════════════════════════════════════
# Transport
# ═══════════════════════════════════════════════════════════════════════

def test_proxy_url_is_built_from_project_settings(monkeypatch):
    """The feed blocks a bulk pull by address; the project's existing SOCKS5
    proxy is what makes the download finish at all."""
    from app.config import settings
    monkeypatch.setattr(settings, "socks5_host", "proxy.example", raising=False)
    monkeypatch.setattr(settings, "socks5_port", 1080, raising=False)
    monkeypatch.setattr(settings, "socks5_user", "", raising=False)
    monkeypatch.setattr(settings, "socks5_pass", "", raising=False)
    assert nc.proxy_url() == "socks5://proxy.example:1080"


def test_proxy_credentials_are_url_escaped(monkeypatch):
    """A password with @ or : in it would otherwise split the URL and send the
    request to a host named after part of the password."""
    from app.config import settings
    monkeypatch.setattr(settings, "socks5_host", "proxy.example", raising=False)
    monkeypatch.setattr(settings, "socks5_port", 1080, raising=False)
    monkeypatch.setattr(settings, "socks5_user", "a@b", raising=False)
    monkeypatch.setattr(settings, "socks5_pass", "p:w@rd", raising=False)
    url = nc.proxy_url()
    assert url == "socks5://a%40b:p%3Aw%40rd@proxy.example:1080"
    assert url.count("@") == 1 or url.rsplit("@", 1)[1] == "proxy.example:1080"


def test_no_proxy_when_unconfigured(monkeypatch):
    from app.config import settings
    monkeypatch.setattr(settings, "socks5_host", "", raising=False)
    monkeypatch.setattr(settings, "socks5_port", 0, raising=False)
    assert nc.proxy_url() is None


def test_months_between_is_inclusive():
    from datetime import date
    out = nc.months_between(date(2025, 11, 1), date(2026, 2, 1))
    assert out == [(2025, 11), (2025, 12), (2026, 1), (2026, 2)]
