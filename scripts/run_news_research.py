"""Run only the news-research stage without recommendation or notification."""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone

from app.config import Settings
from data.artifacts import SnapshotStore
from domain.models import QuoteSnapshot
from scripts.common import build_news_research_provider, parse_codes


def _quotes_from_codes(codes: list[str]) -> list[QuoteSnapshot]:
    return [
        QuoteSnapshot(
            code=code,
            name=code,
            market="sh" if code.startswith(("5", "6")) else "sz",
            price=0,
            pre_close=0,
            open=0,
            high=0,
            low=0,
            volume=0,
            amount=0,
            pct_change=0,
            timestamp=datetime.now(timezone.utc),
            source="news-research-input",
        )
        for code in codes
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description="独立运行A股消息面 research skill")
    parser.add_argument("--codes", help="逗号分隔股票代码；不传则使用最新行情快照")
    parser.add_argument("--snapshot", help="指定 MarketSnapshot 目录")
    parser.add_argument("--force", action="store_true", help="忽略15分钟刷新缓存")
    parser.add_argument("--json", action="store_true", help="输出完整结构化结果")
    args = parser.parse_args()
    settings = Settings()
    provider = build_news_research_provider(settings)
    if provider is None:
        raise SystemExit("NEWS_RESEARCH_ENABLED=false，消息 research 未启用")
    codes = parse_codes(args.codes)
    if codes:
        quotes = _quotes_from_codes(codes)
    else:
        store = SnapshotStore(settings.snapshot_dir)
        path = args.snapshot or store.latest()
        if not path:
            raise SystemExit("没有可用快照，请传入 --codes 或 --snapshot")
        quotes = store.read(path).quotes
    if args.force and hasattr(provider, "refresh_interval_seconds"):
        provider.refresh_interval_seconds = 0
    rows = provider.fetch(quotes)
    live = sum(row.get("news_quality") == "live" for row in rows.values())
    events = sum(len(row.get("news_evidence") or []) for row in rows.values())
    if args.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
    else:
        print(f"消息研究完成：股票 {len(rows)} 只，实时证据股票 {live} 只，证据 {events} 条")
        print(f"证据文件：{settings.news_research_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
