"""The article evolution has to leave something behind, and read the page.

Two defects made the scheduled run pointless before it was ever scheduled:

  * ArticleEvolutionLog called itself persistent and wrote nothing. Every run
    classified the same five articles, logged "evolved" and dropped them, so
    `is_processed` never once returned True for anything learned.
  * Both the classifier and the component extractor were handed an empty
    description, so they judged an article by its headline. Of the first
    twenty articles, eighteen landed in Strategy ID 5 — whose keyword list
    contains "indicator" and "стратеги", which almost any MQL5 title matches —
    and eighteen produced no components at all.

Neither failure is visible from outside: the job reports success either way.
These tests are what notices.
"""
import json

import pytest

from app.services.quant.article_log import ArticleEvolutionLog
from app.services.quant.auto_evolution import _parse_articles

ITEM = '''
<section class="articles-item__content">
  <header>
    <h3 class="articles-item__title">
      <a href="/ru/articles/{id}">{title}</a>
    </h3>
  </header>
  {desc}
</section>
'''
DESC = '<div class="articles-item__description">{text}</div>'


def listing(*items) -> str:
    out = '<html><body><div class="articles">'
    for aid, title, desc in items:
        out += ITEM.format(id=aid, title=title,
                           desc=DESC.format(text=desc) if desc else "")
    return out + "</div></body></html>"


def make_log(tmp_path):
    return ArticleEvolutionLog(store_path=tmp_path / "store.json")


# ─────────────────────────── persistence ────────────────────────────

def test_a_recorded_article_survives_the_process(tmp_path):
    """The whole point of scheduling. Record, throw the object away, re-read."""
    store = tmp_path / "store.json"
    first = ArticleEvolutionLog(store_path=store)
    assert not first.is_processed(999001)

    first.record(article_id=999001, url="u", title="t", main_strategy_id=4,
                 secondary_ids=[1], components_extracted=["breakout_confirmation"],
                 branch_impact="b", evolution_summary="s")

    second = ArticleEvolutionLog(store_path=store)
    assert second.is_processed(999001), (
        "статья не пережила процесс — планировщик будет каждый раз "
        "обрабатывать одни и те же статьи заново"
    )
    got = next(a for a in second.articles if a.article_id == 999001)
    assert got.components_extracted == ["breakout_confirmation"]
    assert got.main_strategy_id == 4


def test_the_builtin_history_is_not_copied_into_the_store(tmp_path):
    """The baseline lives in code. Duplicating it makes the two diverge."""
    log = make_log(tmp_path)
    builtin = {a.article_id for a in log.articles}
    assert builtin, "встроенная история пуста — тест ничего не проверяет"

    log.record(article_id=999002, url="u", title="t", main_strategy_id=5,
               secondary_ids=[], components_extracted=[],
               branch_impact="b", evolution_summary="s")

    saved = json.loads((tmp_path / "store.json").read_text(encoding="utf-8"))
    ids = {a["article_id"] for a in saved["articles"]}
    assert ids == {999002}
    assert not (ids & builtin)


def test_recording_a_known_article_twice_does_not_duplicate_it(tmp_path):
    log = make_log(tmp_path)
    for _ in range(3):
        log.record(article_id=999003, url="u", title="t", main_strategy_id=5,
                   secondary_ids=[], components_extracted=[],
                   branch_impact="b", evolution_summary="s")
    reloaded = ArticleEvolutionLog(store_path=tmp_path / "store.json")
    assert sum(1 for a in reloaded.articles if a.article_id == 999003) == 1


def test_a_corrupt_store_does_not_take_the_dashboard_down(tmp_path):
    """/quant/articles must still answer when the audit trail is unreadable."""
    store = tmp_path / "store.json"
    store.write_text("{not json at all", encoding="utf-8")
    log = ArticleEvolutionLog(store_path=store)
    assert log.get_stats()["total_articles_processed"] > 0


def test_a_malformed_entry_is_skipped_not_fatal(tmp_path):
    store = tmp_path / "store.json"
    store.write_text(json.dumps({"articles": [
        {"article_id": "не число"},
        {"no_id_at_all": True},
        {"article_id": 999004, "title": "ok", "main_strategy_id": 2,
         "secondary_ids": [], "components_extracted": [], "url": "u",
         "branch_impact": "", "evolution_summary": "", "processed_at": ""},
    ]}), encoding="utf-8")
    log = ArticleEvolutionLog(store_path=store)
    assert log.is_processed(999004)


def test_saving_to_an_unwritable_path_never_raises(tmp_path):
    """A log that cannot write its file must not break the caller."""
    log = ArticleEvolutionLog(store_path=tmp_path / "store.json")
    log.store_path = tmp_path          # a directory, not a file
    log.record(article_id=999005, url="u", title="t", main_strategy_id=5,
               secondary_ids=[], components_extracted=[],
               branch_impact="b", evolution_summary="s")
    assert log.is_processed(999005)


# ──────────────────────────── parsing ───────────────────────────────

def test_descriptions_are_read_not_left_empty():
    html = listing((24757, "Энтропийный пулинг", "Скользящие окна задают вектор "
                   "вероятностей; реализуем энтропийный пулинг в MQL5."))
    got = _parse_articles(html)
    assert len(got) == 1
    assert got[0]["id"] == 24757
    assert "энтропийный пулинг" in got[0]["description"].lower(), (
        "описание не прочитано — классификатор снова будет судить по заголовку"
    )


def test_a_missing_description_does_not_borrow_the_next_one():
    """The exact reason this is a split and not one regex across both fields."""
    html = listing(
        (111111, "Статья без описания", ""),
        (222222, "Статья с описанием", "нейронная сеть и ONNX"),
    )
    got = {a["id"]: a for a in _parse_articles(html)}
    assert got[111111]["description"] == "", (
        f"описание соседа утекло в статью без описания: "
        f"{got[111111]['description']!r}"
    )
    assert "ONNX" in got[222222]["description"]


def test_html_entities_and_tags_are_cleaned():
    html = listing((333333, "Risk &amp; Money", "<b>стоп-лосс</b> &mdash; где ставить"))
    got = _parse_articles(html)[0]
    assert got["title"] == "Risk & Money"
    assert "<b>" not in got["description"]
    assert "стоп-лосс" in got["description"]


def test_a_changed_layout_degrades_to_titles_instead_of_returning_nothing():
    """A silent zero is the failure this project has already paid for twice."""
    html = ('<div><a href="/ru/articles/44444">Заголовок достаточной длины</a></div>')
    got = _parse_articles(html)
    assert len(got) == 1
    assert got[0]["id"] == 44444
    assert got[0]["description"] == ""


def test_junk_links_are_rejected():
    html = listing((999, "Слишком маленький id", "x"), (555555, "Кратко", "x"))
    assert _parse_articles(html) == []


@pytest.mark.parametrize("count", [25, 40])
def test_the_listing_is_capped(count):
    html = listing(*[(600000 + i, f"Заголовок статьи номер {i}", "текст")
                     for i in range(count)])
    assert len(_parse_articles(html)) == 20
