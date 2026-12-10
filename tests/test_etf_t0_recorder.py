from __future__ import annotations

import sqlite3
from datetime import datetime, time as dtime

from etf_t0.recorder import CN_TZ, FactorRecorder, RecorderConfig
from etf_t0.sources import parse_naver, parse_sina, parse_tencent
from etf_t0.store import FactorStore


def _tencent_line(symbol: str, price: str, kind: str = "ETF") -> str:
    fields = [""] * 88
    fields[1], fields[2], fields[3], fields[4], fields[6] = "中韩半导体ETF华泰柏瑞", symbol[2:], price, "3.730", "105590986"
    fields[9], fields[10], fields[19], fields[20] = "3.859", "555", "3.860", "4879"
    fields[30], fields[32], fields[37] = "20261210142356", "3.46", "4113751"
    fields[61], fields[77], fields[78], fields[81] = kind, "9.15", "3.5356", "3.4601"
    return f'v_{symbol}="' + "~".join(fields) + '";\n'


def test_parse_tencent_etf_fields():
    [row] = parse_tencent(_tencent_line("sh513310", "3.859"))
    assert row["symbol"] == "sh513310" and row["price"] == 3.859 and row["prev_close"] == 3.73
    assert row["bid1"] == 3.859 and row["ask1"] == 3.86 and row["bid1_volume"] == 55500
    assert row["volume"] == 10559098600 and row["amount"] == 41137510000
    assert row["iopv"] == 3.5356 and row["premium_pct"] == 9.15 and row["nav"] == 3.4601
    assert row["source_time"] == "2026-12-10T14:23:56"


def test_parse_tencent_non_fund_has_no_iopv():
    [row] = parse_tencent(_tencent_line("sh600000", "10.0", kind="GP"))
    assert row["iopv"] is None and row["premium_pct"] is None


def test_parse_naver_applies_falling_sign():
    payload = {"datas": [
        {"itemCode": "005930", "stockName": "삼성전자", "closePriceRaw": "188200",
         "compareToPreviousClosePriceRaw": "5800", "fluctuationsRatioRaw": "3.18",
         "compareToPreviousPrice": {"code": "2"}, "localTradedAt": "2026-12-10T15:24:00+09:00",
         "accumulatedTradingVolumeRaw": "13465046", "accumulatedTradingValueRaw": "2528511000000"},
        {"itemCode": "000660", "stockName": "SK하이닉스", "closePriceRaw": "1000",
         "compareToPreviousClosePriceRaw": "50", "fluctuationsRatioRaw": "4.76",
         "compareToPreviousPrice": {"code": "5"}},
    ]}
    samsung, hynix = parse_naver(payload)
    assert samsung["symbol"] == "kr005930" and samsung["prev_close"] == 182400 and samsung["pct_change"] == 3.18
    assert hynix["pct_change"] == -4.76 and hynix["prev_close"] == 1050


def test_parse_sina_kinds():
    text = (
        'var hq_str_b_KOSPI="韩国KOSPI指数,5368.6400,107.76,2.05,2:27 AM,14:27:00,2026-12-10,14:20:00,1,2,3,4,0";\n'
        'var hq_str_fx_susdkrw="14:23:50,1319.7,1320.2,1318.070000,6.5e+04,1317.31,1322.1,1315.6,1319.7,'
        '美元兑韩元即期汇率,0.13,1.7,0.004934,,1561.5,1310.3,,2026-12-10";\n'
        'var hq_str_hf_NQ="26546.950,,26570.250,26572.000,27058.000,26323.750,14:24:00,26884.250,27014.500,'
        '0,2,1,2026-12-10,纳斯达克指数期货,0";\n'
        'var hq_str_gb_$sox="费交所半导体股指数,9228.1441,3.29,2026-12-10 09:18:14,294.3212";\n'
    )
    rows = {row["symbol"]: row for row in parse_sina(text)}
    assert rows["b_KOSPI"]["price"] == 5368.64 and rows["b_KOSPI"]["pct_change"] == 2.05
    assert rows["fx_susdkrw"]["price"] == 1319.7 and rows["fx_susdkrw"]["prev_close"] == 1318.07
    assert round(rows["hf_NQ"]["pct_change"], 2) == round((26546.95 / 26884.25 - 1) * 100, 2)
    assert rows["gb_$sox"]["price"] == 9228.1441 and rows["gb_$sox"]["source_time"] == "2026-12-10T09:18:14"


class _FakeSources:
    def __init__(self):
        self.price = 3.86
        self.fail = False

    def names(self):
        return ["tencent"]

    def fetch(self, source):
        if self.fail:
            raise ConnectionError("blocked")
        return parse_tencent(_tencent_line("sh513310", f"{self.price:.3f}"))

    def fetch_nav_history(self, fund_code):
        return [{"date": "2026-12-09", "nav": 3.4601, "pct_change": -1.12}]


def test_recorder_writes_only_changed_rows_and_backs_off(tmp_path):
    db = tmp_path / "f.db"
    sources = _FakeSources()
    now = datetime(2026, 12, 10, 10, 0, tzinfo=CN_TZ)
    recorder = FactorRecorder(sources, FactorStore(db), RecorderConfig(interval_seconds=10), clock=lambda: now)

    assert recorder.poll_once()["written"] == 1
    assert recorder.poll_once()["written"] == 0          # unchanged quote is skipped
    sources.price = 3.87
    assert recorder.poll_once()["written"] == 1          # change is recorded

    sources.fail = True
    assert recorder.poll_once()["errors"] == 1
    sources.fail = False
    assert recorder.poll_once() == {"fetched": 0, "written": 0, "errors": 0}  # still in backoff

    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM quotes").fetchone()[0] == 2
        assert conn.execute("SELECT nav FROM nav_history WHERE date='2026-12-09'").fetchone()[0] == 3.4601


def test_recording_window():
    recorder = FactorRecorder(_FakeSources(), None, RecorderConfig(window_start=dtime(8, 0), window_end=dtime(15, 5)))
    assert recorder.in_window(datetime(2026, 12, 10, 9, 0, tzinfo=CN_TZ))
    assert not recorder.in_window(datetime(2026, 12, 10, 15, 30, tzinfo=CN_TZ))
    assert not recorder.in_window(datetime(2026, 12, 12, 10, 0, tzinfo=CN_TZ))  # Saturday
    wait = recorder.seconds_until_window(datetime(2026, 12, 11, 16, 0, tzinfo=CN_TZ))  # Friday after close
    assert wait == (datetime(2026, 12, 14, 8, 0, tzinfo=CN_TZ) - datetime(2026, 12, 11, 16, 0, tzinfo=CN_TZ)).total_seconds()
