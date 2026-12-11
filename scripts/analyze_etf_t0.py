from __future__ import annotations

import argparse
import warnings

from etf_t0.analysis import analyze


def main() -> None:
    parser = argparse.ArgumentParser(description="分析某一天记录的 513310 因子数据（只读）")
    parser.add_argument("--date", help="YYYY-MM-DD，默认最近一个有记录的日期")
    parser.add_argument("--db", default="data/etf_t0/factors.db")
    args = parser.parse_args()
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    print("\n".join(analyze(args.db, args.date)))


if __name__ == "__main__":
    main()
