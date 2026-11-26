"""Scheduled run of the article evolution: fetch MQL5, classify, record.

Run by WEF_ArticleEvolution (Windows Task Scheduler) through
run_evolution.bat, which appends the output to scripts/evolution.log.

Exit codes matter here. This project has twice had a scheduled job keep
reporting success while producing nothing — the LLM parser sat dead for 15
days, and the channel stopped publishing for two weeks — because a silent
failure and an idle day look identical in a log. So:

    0  articles were recorded, or there were genuinely none new
    1  the fetch or the parse returned nothing

Exit 1 is the one that matters: mql5.com is reachable and publishes daily, so
"no articles at all" means the page moved, the HTML changed under the regex,
or the network blocked it. Task Scheduler records the code in Last Result,
which makes the difference visible without reading the log.
"""
import argparse
import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.services.quant.article_log import article_log  # noqa: E402
from app.services.quant.auto_evolution import check_and_evolve  # noqa: E402


async def main(limit: int) -> int:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")
    before = article_log.get_stats()["total_articles_processed"]
    print(f"\n===== {stamp} | эволюция по статьям | в журнале {before} =====")
    print(f"хранилище: {article_log.store_path}")

    res = await check_and_evolve(limit=limit, force=True)
    status = res.get("status")

    if status == "no_articles":
        print("ОШИБКА: со страницы статей не разобрано ни одной записи.")
        print("  Это не пустой день — mql5.com публикует статьи ежедневно.")
        print("  Проверьте MQL5_ARTICLES_URL и шаблон разбора в auto_evolution.py.")
        return 1

    checked = res.get("checked", 0)
    if status == "up_to_date":
        print(f"новых нет: просмотрено {checked}, все уже в журнале")
        return 0

    print(f"просмотрено {checked}, новых обработано {res.get('new_count', 0)}:")
    for a in res.get("processed", []):
        comps = ", ".join(a["components"]) or "—"
        print(f"  #{a['id']}  ID{a['strategy_id']}  {a['title'][:72]}")
        print(f"       компоненты: {comps}")

    after = article_log.get_stats()["total_articles_processed"]
    print(f"в журнале: {before} -> {after}")

    # The claim this script exists to make is that the record survives the
    # process. Verify it against the file rather than against memory.
    import json
    if article_log.store_path.exists():
        saved = json.loads(article_log.store_path.read_text(encoding="utf-8"))
        print(f"сохранено на диск: {len(saved.get('articles', []))} выученных статей")
    else:
        print("ВНИМАНИЕ: файл хранилища не создан — запись не переживёт процесс")
        return 1
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--limit", type=int, default=20,
                   help="сколько новых статей взять за один прогон (по умолчанию 20)")
    args = p.parse_args()
    sys.exit(asyncio.run(main(args.limit)))
