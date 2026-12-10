from __future__ import annotations

import argparse
import time
from dataclasses import replace
from datetime import date

from app.config import Settings
from app.market_schedule import AShareMarketSchedule
from scripts.common import build_pipeline, parse_codes


def main() -> None:
    parser = argparse.ArgumentParser(description="持续运行 A 股实时监控")
    parser.add_argument("--codes", help="逗号分隔的股票代码；不传则动态扫描全市场热门股票")
    parser.add_argument("--universe-limit", type=int, help="动态热门股票数量，默认由 MONITOR_UNIVERSE_LIMIT 控制")
    parser.add_argument("--include-star", action="store_true", help="纳入 688/689 科创板股票")
    parser.add_argument("--channels", default="console", help="console,feishu,wecom,dingtalk")
    parser.add_argument("--interval", type=int, default=60, help="刷新间隔秒数")
    parser.add_argument("--auction-interval", type=int, help="集合竞价/盘后观察刷新间隔秒数，默认由 MONITOR_AUCTION_INTERVAL 控制")
    parser.add_argument("--ignore-market-hours", action="store_true", help="忽略交易时段限制，持续请求（调试用）")
    parser.add_argument("--no-dashboard", action="store_true", help="不启动本地推送 dashboard")
    parser.add_argument("--dashboard-host", default="127.0.0.1", help="dashboard 监听地址，默认 127.0.0.1")
    parser.add_argument("--dashboard-port", type=int, default=8765, help="dashboard 监听端口，默认 8765")
    args = parser.parse_args()
    settings = Settings()
    if args.universe_limit:
        settings = replace(settings, universe_limit=max(1, min(args.universe_limit, 1000)))
    pipeline = build_pipeline([item.strip() for item in args.channels.split(",") if item.strip()], settings, include_star=args.include_star)
    codes = parse_codes(args.codes)
    holidays = {
        date.fromisoformat(item.strip())
        for item in settings.trading_holidays.split(",")
        if item.strip()
    }
    schedule = AShareMarketSchedule(holidays=holidays)
    auction_interval = max(5, args.auction_interval or settings.auction_interval)
    dashboard_server = None
    if not args.no_dashboard:
        try:
            from web.dashboard import start_dashboard

            dashboard_server, _dashboard_thread = start_dashboard(
                host=args.dashboard_host,
                port=args.dashboard_port,
                db_path=settings.db_path,
            )
        except OSError as exc:
            print(f"dashboard failed to start at http://{args.dashboard_host}:{args.dashboard_port}: {exc}")
    while True:
        try:
            state = schedule.state_at()
            if not args.ignore_market_hours:
                if not state.is_request_window:
                    # Index daily history is also useful when starting after close.
                    # No stock scans, model calls or notifications occur here.
                    pipeline.refresh_index_context()
                    wait_seconds = schedule.seconds_until_next_request(minimum=5)
                    print(f"market session={state.session.value}; next request in {wait_seconds}s")
                    time.sleep(min(wait_seconds, max(60, settings.index_refresh_seconds)))
                    continue
            if not settings.stock_recommendation_enabled:
                # Index-only mode: no stock scan, recommendation, model call or
                # snapshot is produced. Index context and index alerts still run.
                pipeline.refresh_index_context()
                print(f"monitor cycle: session={state.session.value} index_only=true")
                time.sleep(max(60, settings.index_refresh_seconds))
                continue
            result = pipeline.run_once(codes)
            print(
                f"monitor cycle: session={state.session.value} quotes={len(result['quotes'])} "
                f"recommendations={len(result.get('recommendations', []))} "
                f"observations={result.get('recommendation_status', {}).get('观察', 0)} "
                f"model_calls={result.get('model_calls', 0)} events={len(result['events'])} "
                f"manual_review_events={result.get('manual_review_events', 0)} "
                f"notifications_sent={result.get('notifications_sent', 0)} "
                f"gate_status={result.get('decision_status', {})}"
            )
        except KeyboardInterrupt:
            print("monitor stopped")
            if dashboard_server is not None:
                dashboard_server.shutdown()
                dashboard_server.server_close()
            return
        except Exception as exc:
            print(f"monitor cycle failed: {exc}")
        is_auction = state.session.value in {"pre_open_auction", "closing_auction", "post_close"}
        sleep_seconds = auction_interval if is_auction else max(5, args.interval)
        if not args.ignore_market_hours and state.next_close is not None:
            remaining = int((state.next_close - schedule.localize()).total_seconds())
            if remaining > 0:
                sleep_seconds = min(sleep_seconds, remaining)
        time.sleep(sleep_seconds)


if __name__ == "__main__":
    main()
