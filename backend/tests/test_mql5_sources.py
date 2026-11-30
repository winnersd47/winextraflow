"""Guards for the two MQL5 mistakes the compiler does not stop.

The advisors are not covered by the Python suite — they run inside the
terminal — so a mistake in them surfaces as "the bridge received nothing"
with no traceback anywhere. Two shapes have already happened:

* `char buf[]` passed to SocketSend/SocketRead. This one the compiler does
  reject, and it blocked all eight advisors at once because the buffers live
  in the shared header. Pinned anyway: the fix is a single letter and is easy
  to undo while editing nearby code.

* `return StringTrimRight(s)`. StringTrimRight trims in place and returns the
  NUMBER of characters it removed, so this returns "1" where the caller
  expects the server's JSON. The compiler only warns — "implicit conversion
  from 'int' to 'string'" — and an .ex5 is produced, connects, sends, reads,
  and then throws the answer away.

Both are source-level checks on purpose: they must hold for every advisor,
including ones added later, and they must not need a terminal to run.
"""
from pathlib import Path

import pytest

MT5_DIR = Path(__file__).resolve().parents[2] / "mt5"
SOURCES = sorted(MT5_DIR.glob("*.mq5")) + sorted(MT5_DIR.glob("*.mqh"))


def test_the_sources_are_where_the_tests_expect_them():
    """A moved folder must fail loudly, not silently pass every check below."""
    assert SOURCES, f"не найдено ни одного исходника MQL5 в {MT5_DIR}"


@pytest.mark.parametrize("src", SOURCES, ids=lambda p: p.name)
def test_socket_buffers_are_uchar(src: Path):
    """SocketSend/SocketRead are declared with uchar&[]; char[] will not convert."""
    text = src.read_text(encoding="utf-8", errors="replace")
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("//"):
            continue
        assert "char " not in stripped.replace("uchar ", ""), (
            f"{src.name}:{lineno} объявляет буфер как char — "
            f"SocketSend/SocketRead принимают uchar&[]: {stripped}"
        )


@pytest.mark.parametrize("src", SOURCES, ids=lambda p: p.name)
def test_string_trim_is_not_returned_as_a_value(src: Path):
    """StringTrim* returns a count, not the trimmed string."""
    text = src.read_text(encoding="utf-8", errors="replace")
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("//"):
            continue
        for fn in ("StringTrimRight", "StringTrimLeft"):
            assert not stripped.startswith(f"return {fn}("), (
                f"{src.name}:{lineno} возвращает результат {fn} — это число "
                f"снятых символов, а не строка; резать надо на месте, "
                f"возвращать саму переменную"
            )


# ───────────────────── indexing direction ─────────────────────
#
# The third shape, and the most expensive so far. MQL5's Copy* functions fill
# the destination array OLDEST FIRST unless ArraySetAsSeries is called on it,
# while every advisor was written as though index 0 were the current bar.
# Nothing warns — the code compiles, runs, and reads real numbers from the
# wrong end of the window:
#
#   S1  slope = slow[0] - slow[SlopeBars] came out NEGATED, so the "trend
#       following" buy rule required the slow EMA to be falling. It also
#       compared the fast EMA of the previous bar against the slow EMA of
#       five bars earlier. The rule it traded for weeks is in no comment.
#   S4  the volume filter tested the OLDEST bar of its window against the
#       average of the nineteen that followed it.
#   S2  survived only because MathAbs made the direction irrelevant.
#
# The rule: a Copy* that asks for more than one element must pin the
# indexing. A single element has no order, so those are exempt. Code that
# genuinely wants oldest-first says so with a `chronological` comment — the
# bridge does, because the platform reads closes[-1] as the latest bar.

COPY_FNS = ("CopyBuffer", "CopyRates", "CopyTime", "CopyOpen", "CopyHigh",
            "CopyLow", "CopyClose", "CopyTickVolume", "CopyRealVolume",
            "CopySpread")


def _copy_calls(text: str):
    """Yield (lineno, fn, count_arg, dest_array) for every Copy* call."""
    for lineno, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("//"):
            continue
        for fn in COPY_FNS:
            start = stripped.find(fn + "(")
            if start < 0:
                continue
            inner = stripped[start + len(fn) + 1:]
            depth, buf = 0, ""
            for ch in inner:
                if ch == "(":
                    depth += 1
                elif ch == ")" and depth == 0:
                    break
                elif ch == ")":
                    depth -= 1
                buf += ch
            args = [a.strip() for a in buf.split(",")] if buf else []
            if len(args) < 2:
                continue
            yield lineno, fn, args[-2], args[-1].rstrip("[]").strip()


@pytest.mark.parametrize("src", SOURCES, ids=lambda p: p.name)
def test_multi_element_copies_pin_their_indexing(src: Path):
    """Index 0 must mean what the surrounding code thinks it means."""
    text = src.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    for lineno, fn, count, dest in _copy_calls(text):
        if count == "1":
            continue                      # one element has no ordering
        if f"ArraySetAsSeries({dest}" in text:
            continue
        # An explicit opt-out, stated near the call.
        window = " ".join(lines[max(0, lineno - 7):lineno])
        if "chronological" in window.lower():
            continue
        raise AssertionError(
            f"{src.name}:{lineno} — {fn} просит {count} элементов в {dest}[], "
            f"но порядок не закреплён. Без ArraySetAsSeries({dest}, true) "
            f"индекс 0 — САМЫЙ СТАРЫЙ бар окна, а не текущий. Именно так S1 "
            f"месяцами считала наклон с обратным знаком. Если старый-первым "
            f"нужен намеренно — напишите рядом комментарий со словом "
            f"chronological."
        )


def test_the_guard_would_have_caught_the_s1_defect():
    """The check is worth nothing if it does not reject the original line."""
    broken = ("void f(){ double slow[];\n"
              "   if(CopyBuffer(hSlow, 0, 0, SlopeBars + 1, slow) < 1) return;\n"
              "   double slope = slow[0] - slow[SlopeBars]; }")
    calls = list(_copy_calls(broken))
    assert calls, "разбор не нашёл вызов CopyBuffer — проверка слепа"
    lineno, fn, count, dest = calls[0]
    assert fn == "CopyBuffer"
    assert count == "SlopeBars + 1"
    assert dest == "slow"
    assert "ArraySetAsSeries(slow" not in broken


def test_single_element_copies_stay_exempt():
    """WefATR copies one value; demanding AS_SERIES there would be noise."""
    ok = "   if(CopyBuffer(g_atrHandle, 0, 0, 1, buf) < 1)\n      return 0.0;"
    assert [c[2] for c in _copy_calls(ok)] == ["1"]


# ═══════════════════════════════════════════════════════════════════════
# Every path that sends an order consults the news gate
# ═══════════════════════════════════════════════════════════════════════
#
# S1..S6 reach the market through WefAct, so one check there covers all six.
# S7 does not: it executes inline, because cmd=signal has already stored the
# decision and WefAct would report it twice. That exception is exactly how an
# advisor ends up outside a filter everyone assumes is global — S7 was the one
# advisor still trading through releases until the gate was added to it by
# hand. This finds the next such path at the source, before it runs.

ORDER_SENDERS = [p for p in SOURCES
                 if "OrderSend(" in p.read_text(encoding="utf-8", errors="replace")]


def test_at_least_one_source_sends_orders():
    """If the scan finds nothing, the check below passes vacuously."""
    assert ORDER_SENDERS, "ни один исходник не вызывает OrderSend — проверка слепа"


@pytest.mark.parametrize("src", ORDER_SENDERS, ids=lambda p: p.name)
def test_order_paths_check_the_news_gate(src: Path):
    text = src.read_text(encoding="utf-8", errors="replace")
    assert "WefNewsBlackout(" in text, (
        f"{src.name} выставляет ордер, но не спрашивает WefNewsBlackout — "
        f"этот советник будет торговать сквозь релизы, пока остальные стоят"
    )


def test_the_gate_runs_before_the_order_not_after(src=None):
    """A gate consulted after OrderSend would block nothing.

    Checked by position in the file: in every order-sending source the first
    WefNewsBlackout call must come before the first OrderSend.
    """
    for path in ORDER_SENDERS:
        text = path.read_text(encoding="utf-8", errors="replace")
        gate = text.index("WefNewsBlackout(")
        order = text.index("OrderSend(")
        assert gate < order, (
            f"{path.name}: WefNewsBlackout вызывается после OrderSend"
        )


def test_the_gate_distinguishes_unreadable_from_empty():
    """"Could not check" must not be returned as "nothing scheduled".

    CalendarValueHistory answers -1 on failure and 0 when a window is simply
    quiet. Reading one as the other turns the filter off silently — the exact
    failure shape this project keeps paying for.
    """
    text = (MT5_DIR / "WEF_Common.mqh").read_text(encoding="utf-8",
                                                  errors="replace")
    assert "if(n < 0)" in text, (
        "WefNewsHitFor должен отличать ошибку календаря (-1) от пустого окна (0)"
    )
    assert "MQL_TESTER" in text, (
        "поведение при недоступном календаре должно отличаться в тестере"
    )
