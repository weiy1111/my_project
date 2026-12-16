from __future__ import annotations

import argparse
import warnings

from etf_t0.analysis import analyze, rhythm_summary


def main() -> None:
    parser = argparse.ArgumentParser(description="分析某一天记录的 513310 因子数据（只读）")
    parser.add_argument("--date", help="YYYY-MM-DD，默认最近一个有记录的日期")
    parser.add_argument("--db", default="data/etf_t0/factors.db")
    parser.add_argument("--summary", action="store_true", help="输出所有记录日的溢价日内节奏和停牌汇总")
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    print("\n".join(rhythm_summary(args.db) if args.summary else analyze(args.db, args.date)))


if __name__ == "__main__":
    main()
