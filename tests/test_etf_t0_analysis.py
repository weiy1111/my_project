from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np

from etf_t0.analysis import A_WEIGHTS, K_WEIGHTS, _grid_replay, analyze
from etf_t0.recorder import CN_TZ
from etf_t0.store import FactorStore


def _fill(db, with_holdings: bool, minutes: int = 330):
    store = FactorStore(db)
    rng = np.random.default_rng(7)
    start = datetime(2026, 12, 11, 9, 30, 10, tzinfo=CN_TZ)
    price, iopv, volume, amount = 3.70, 3.35, 1e8, 3.7e8
    for i in range(minutes * 6):
        ts = start + timedelta(seconds=10 * i)
        if ts.time() > datetime(2026, 1, 1, 15, 0).time():
            break
        shock = rng.normal(0, 0.0005)
        iopv *= 1 + shock
        price = round(price * (1 + shock + rng.normal(0, 0.0003)), 3)
        volume += 1e5
        amount += 1e5 * price
        rows = [{"symbol": "sh513310", "name": "513310", "source": "t", "price": price, "prev_close": 3.81,
                 "pct_change": (price / 3.81 - 1) * 100, "volume": volume, "amount": amount,
                 "bid1": round(price - 0.001, 3), "ask1": price, "iopv": round(iopv, 4),
                 "premium_pct": round((price / iopv - 1) * 100, 2), "nav": 3.51},
                {"symbol": "sh512480", "name": "512480", "source": "t", "price": 0.8 * (1 + shock), "pct_change": -1.0}]
        if with_holdings:
            for sym in list(A_WEIGHTS) + list(K_WEIGHTS):
                rows.append({"symbol": sym, "name": sym, "source": "t", "price": 100 * (1 + shock), "pct_change": 0.5})
        store.append(ts.isoformat(), rows)


def test_analysis_runs_all_sections_with_holdings(tmp_path):
    db = tmp_path / "f.db"
    _fill(db, with_holdings=True)
    text = "\n".join(analyze(db, "2026-12-11"))
    for section in ("0. 2026-12-11 概况", "1. IOPV", "2. 领先滞后", "3. 溢价偏离", "4. 波动", "5. 网格回放"):
        assert section in text
    assert "A_basket" in text and "持仓股完整记录起点" in text


def test_analysis_skips_basket_sections_without_holdings(tmp_path):
    db = tmp_path / "f.db"
    _fill(db, with_holdings=False)
    text = "\n".join(analyze(db))  # default = latest recorded day
    assert "只记录到 0/" in text and "A_basket" not in text and "5. 网格回放" in text


def test_analysis_reports_insufficient_data(tmp_path):
    db = tmp_path / "f.db"
    _fill(db, with_holdings=False, minutes=2)
    assert "数据不足" in analyze(db, "2026-12-11")[0]


def test_grid_replay_round_trip():
    import pandas as pd

    idx = pd.date_range("2026-12-11 09:45", periods=5, freq="10s")
    sess = pd.DataFrame({"bid1": [3.699, 3.669, 3.669, 3.700, 0.0], "ask1": [3.700, 3.670, 3.670, 3.701, 0.0],
                         "volume": [1e6] * 5, "amount": [3.7e6] * 5}, index=idx)
    res = _grid_replay(sess, 0.81)  # center 3.700, step 0.030; the zero book after close is ignored
    assert res["step"] == 0.03
    assert [t[1] for t in res["trades"]] == ["买", "卖"]
    assert res["open_lots"] == 0 and round(res["pnl_pct"], 3) == round(0.030 / 3.7 * 100, 3)


def test_suspension_is_reported_and_excluded(tmp_path):
    import sqlite3

    db = tmp_path / "f.db"
    _fill(db, with_holdings=True)
    # Simulate a morning suspension: frozen price, empty book, between 09:30 and 10:30.
    with sqlite3.connect(db) as conn:
        conn.execute("""UPDATE quotes SET price=3.81, bid1=0, ask1=0
                        WHERE symbol='sh513310' AND observed_at < '2026-12-11T10:30:00'""")
    text = "\n".join(analyze(db, "2026-12-11"))
    assert "疑似停牌" in text and "09:30:10–10:29:50" in text
    assert "首个有效价" in text      # the overview starts after the suspension
    assert "3.81  高" not in text    # frozen price is not reported as the open
