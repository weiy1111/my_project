from __future__ import annotations

import argparse
import json
import logging
from datetime import date

from app.config import Settings
from etf_t0.recorder import DEFAULT_NAVER, DEFAULT_SINA, DEFAULT_TENCENT, FactorRecorder, RecorderConfig
from etf_t0.sources import QuoteSources
from etf_t0.store import FactorStore


def main() -> None:
    parser = argparse.ArgumentParser(description="记录 513310 及其候选影响因子的实时行情")
    parser.add_argument("--db", default="data/etf_t0/factors.db", help="独立的 SQLite 文件，不与 monitor.db 共用")
    parser.add_argument("--interval", type=float, default=10.0, help="轮询间隔秒数，默认 10")
    parser.add_argument("--once", action="store_true", help="只采集一轮并打印结果（忽略时间窗口）")
    parser.add_argument("--log", default="data/etf_t0/recorder.log")
    args = parser.parse_args()

    from pathlib import Path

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
    recorder = FactorRecorder(sources, store, RecorderConfig(interval_seconds=max(3.0, args.interval), holidays=holidays))
    if args.once:
        print(json.dumps(recorder.poll_once(), ensure_ascii=False))
        return
    recorder.run_forever()


if __name__ == "__main__":
    main()
