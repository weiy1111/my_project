from __future__ import annotations

import argparse
import json
import logging
from datetime import date
from pathlib import Path

from app.config import Settings
from etf_t0.recorder import DEFAULT_NAVER, DEFAULT_SINA, DEFAULT_TENCENT, FactorRecorder, RecorderConfig
from etf_t0.signals import AsyncNotifier, PaperSignalEngine, format_signal
from etf_t0.sources import QuoteSources
from etf_t0.store import FactorStore

logger = logging.getLogger("etf_t0.signals")


def build_feishu_sender(settings: Settings):
    """Reuse the monitor's Feishu configuration: lark-cli bot first, then webhook."""
    if settings.feishu_chat_id and settings.feishu_cli_profile:
        from notification.feishu_cli import FeishuCliNotifier

        return FeishuCliNotifier(chat_id=settings.feishu_chat_id, profile=settings.feishu_cli_profile,
                                 executable=settings.feishu_cli_path, timeout=settings.feishu_cli_timeout)
    if settings.feishu_webhook:
        from notification.webhooks import FeishuNotifier

        return FeishuNotifier(settings.feishu_webhook)
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description="记录 513310 及其候选影响因子的实时行情，并运行模拟信号")
    parser.add_argument("--db", default="data/etf_t0/factors.db", help="独立的 SQLite 文件，不与 monitor.db 共用")
    parser.add_argument("--interval", type=float, default=10.0, help="轮询间隔秒数，默认 10")
    parser.add_argument("--once", action="store_true", help="只采集一轮并打印结果（忽略时间窗口，不运行模拟信号）")
    parser.add_argument("--log", default="data/etf_t0/recorder.log")
    parser.add_argument("--no-signals", action="store_true", help="只记录数据，不运行模拟信号")
    parser.add_argument("--no-feishu", action="store_true", help="模拟信号只写数据库和日志，不发飞书")
    args = parser.parse_args()

    Path(args.log).parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
        handlers=[logging.StreamHandler(), logging.FileHandler(args.log, encoding="utf-8")]
        if not args.once else [logging.StreamHandler()],
    )
    settings = Settings()
    holidays = {date.fromisoformat(item.strip()) for item in settings.trading_holidays.split(",") if item.strip()}
    sources = QuoteSources(DEFAULT_TENCENT, DEFAULT_NAVER, DEFAULT_SINA)
    store = FactorStore(args.db)
    config = RecorderConfig(interval_seconds=max(3.0, args.interval), holidays=holidays)
    if args.once:
        print(json.dumps(FactorRecorder(sources, store, config).poll_once(), ensure_ascii=False))
        return

    on_cycle = None
    if not args.no_signals:
        sender = None if args.no_feishu else build_feishu_sender(settings)
        feishu = AsyncNotifier(sender) if sender else None

        def notify(signal):
            logger.info("simulated signal\n%s", format_signal(signal))
            if feishu:
                feishu(signal)

        engine = PaperSignalEngine(store=store, notify=notify)
        on_cycle = engine.on_cycle
        logger.info("paper signals enabled; feishu=%s", type(sender).__name__ if sender else "off")
    FactorRecorder(sources, store, config, on_cycle=on_cycle).run_forever()


if __name__ == "__main__":
    main()
