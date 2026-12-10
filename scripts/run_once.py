from __future__ import annotations

import argparse
import json
import logging
from dataclasses import replace

from app.config import Settings
from data.fixture import FixtureProvider
from scripts.common import build_pipeline, parse_codes


def main() -> None:
    parser = argparse.ArgumentParser(description="运行一次 A 股实时推荐扫描")
    parser.add_argument("--codes", help="逗号分隔的股票代码；不传则动态扫描全市场热门股票")
    parser.add_argument("--universe-limit", type=int, help="动态热门股票数量，默认由 MONITOR_UNIVERSE_LIMIT 控制")
    parser.add_argument("--include-star", action="store_true", help="纳入 688/689 科创板股票")
    parser.add_argument("--channels", default="console", help="console,feishu,wecom,dingtalk")
    parser.add_argument("--fixture", help="离线行情 JSON fixture")
    parser.add_argument("--from-snapshot", help="直接从已保存的 MarketSnapshot 运行推荐")
    parser.add_argument("--json", action="store_true", help="输出结构化结果")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = Settings()
    if args.universe_limit:
        settings = replace(settings, universe_limit=max(1, min(args.universe_limit, 1000)))
    pipeline = build_pipeline([item.strip() for item in args.channels.split(",") if item.strip()], settings, include_star=args.include_star)
    if args.from_snapshot:
        result = pipeline.run_from_snapshot(args.from_snapshot)
    elif args.fixture:
        pipeline.provider = FixtureProvider(args.fixture)
        pipeline.enricher = None
        result = pipeline.run_once(parse_codes(args.codes))
    else:
        result = pipeline.run_once(parse_codes(args.codes))
    if args.json:
        print(json.dumps({
            "recommendations": [item.to_dict() for item in result["recommendations"]],
            "decisions": [item.to_dict() for item in result["decisions"]],
            "events": [item.to_dict() for item in result.get("events", [])],
            "notifications_sent": result.get("notifications_sent", 0),
            "manual_review_events": result.get("manual_review_events", 0),
            "recommendation_status": result.get("recommendation_status", {}),
            "decision_status": result.get("decision_status", {}),
            "model_calls": result.get("model_calls", 0),
        }, ensure_ascii=False, indent=2))
    else:
        print(
            f"扫描完成：行情 {len(result['quotes'])} 条，推荐 {len(result['recommendations'])} 条，"
            f"事件 {len(result['events'])} 条，实际发送 {result.get('notifications_sent', 0)} 条"
        )
        print(
            f"推荐状态：{result.get('recommendation_status', {})}；"
            f"门禁状态：{result.get('decision_status', {})}；"
            f"MiMo 调用：{result.get('model_calls', 0)} 次；"
            f"人工复核提醒：{result.get('manual_review_events', 0)} 条"
        )
        print(f"输入快照：{result['snapshot_path']}")
        if result.get("archive_path"):
            print(f"日期归档：{result['archive_path']}")


if __name__ == "__main__":
    main()
