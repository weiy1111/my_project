from __future__ import annotations

import argparse
import sqlite3

from etf_t0.report import TARGET
from etf_t0.signals import replay_day


def main() -> None:
    parser = argparse.ArgumentParser(description="用已记录的数据回放 513310 模拟信号（与实时运行同一套代码）")
    parser.add_argument("--date", help="YYYY-MM-DD；不传则回放所有记录日")
    parser.add_argument("--db", default="data/etf_t0/factors.db")
    args = parser.parse_args()
    with sqlite3.connect(f"file:{args.db}?mode=ro", uri=True) as conn:
        days = [args.date] if args.date else [r[0] for r in conn.execute(
            "SELECT DISTINCT substr(observed_at, 1, 10) FROM quotes WHERE symbol=? ORDER BY 1", (TARGET,))]
    rets = []
    for day in days:
        signals = replay_day(args.db, day)
        trades = [s for s in signals if s.kind == "exit"]
        line = []
        for s in signals:
            if s.kind == "entry":
                line.append(f"{s.ts[11:19]} 买 {s.price:.3f}（溢价 {s.premium:.2f}%）")
            elif s.kind == "exit":
                d = s.detail
                line.append(f"{s.ts[11:19]} 卖 {s.price:.3f} {s.ret_pct:+.2f}%"
                            f"（溢价 {d['premium_change']:+.2f} / IOPV {d['iopv_change']:+.2f}）原因：{s.reason}")
            else:
                line.append(f"{s.ts[11:19]} 提醒：{s.reason}")
        print(f"{day}: " + ("；".join(line) if line else "无信号"))
        rets += [s.ret_pct for s in trades]
    if rets:
        wins = sum(r > 0 for r in rets)
        print(f"合计 {len(rets)} 笔  胜率 {wins / len(rets) * 100:.0f}%  平均 {sum(rets) / len(rets):+.2f}%  "
              f"累计 {sum(rets):+.2f}%  最差 {min(rets):+.2f}%（模拟成交：买按卖一、卖按买一，未计手续费）")
    print("说明：参数基于这几天的数据选取，回放结果属于样本内，不能代表未来表现。")


if __name__ == "__main__":
    main()
