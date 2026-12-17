"""Build the 513310 dashboard payload from the recorder's SQLite file.

Read-only: this module never calls quote sources. The optional
``daily_bars`` argument supplies ETF closing prices for the historical
premium series; callers decide how to fetch and cache them.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

CN_TZ = timezone(timedelta(hours=8))
TARGET = "sh513310"

# Display order, label, group and fund weight (% of NAV, 2026-09-30 quarterly
# report top 10) for every recorded symbol. Weights drift between reports.
HOLDINGS_AS_OF = "2026-09-30"
FACTORS: tuple[tuple[str, str, str, float | None], ...] = (
    (TARGET, "中韩半导体ETF 513310", "标的", None),
    ("iopv", "IOPV（较昨日净值）", "标的", None),
    ("kr000660", "SK 海力士", "韩股权重", 14.85),
    ("kr005930", "三星电子", "韩股权重", 13.95),
    ("kr036930", "周星工程 Jusung", "韩股权重", 3.55),
    ("sh688256", "寒武纪", "A股权重", 6.73),
    ("sz002371", "北方华创", "A股权重", 5.66),
    ("sh688012", "中微公司", "A股权重", 5.07),
    ("sh603986", "兆易创新", "A股权重", 5.02),
    ("sh688008", "澜起科技", "A股权重", 4.92),
    ("sh688981", "中芯国际", "A股权重", 4.84),
    ("sh688041", "海光信息", "A股权重", 4.48),
    ("b_KOSPI", "KOSPI", "韩股", None),
    ("sh512480", "半导体ETF 512480", "A股", None),
    ("sh588200", "科创芯片ETF 588200", "A股", None),
    ("sh512800", "银行ETF 512800", "A股对手盘", None),
    ("hf_NQ", "纳指期货", "美股", None),
    ("gb_$sox", "费城半导体指数", "美股", None),
    ("fx_susdkrw", "美元兑韩元", "汇率", None),
    ("fx_susdcnh", "美元兑离岸人民币", "汇率", None),
)
STALE_SECONDS = 120


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10.0)
    conn.row_factory = sqlite3.Row
    return conn


def _percentile(values: Sequence[float], current: float | None) -> float | None:
    if current is None or not values:
        return None
    return round(sum(1 for v in values if v <= current) / len(values) * 100, 1)


def _beijing_time(value: str | None) -> str | None:
    """Show every source time in Beijing time; Naver reports Korean time (+09:00)."""
    if not value:
        return value
    # Python 3.10 only parses 3 or 6 fractional digits; normalize to 6.
    text = re.sub(r"\.(\d+)", lambda m: "." + (m.group(1) + "000000")[:6], value, count=1)
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return value
    if parsed.tzinfo is None:
        return value
    return parsed.astimezone(CN_TZ).isoformat(timespec="seconds")


def daily_premiums(nav_rows: Iterable[dict], bars: Iterable[dict]) -> list[dict[str, Any]]:
    """Closing premium = ETF close / same-day published NAV - 1."""
    nav = {str(row["date"])[:10]: float(row["nav"]) for row in nav_rows if row.get("nav")}
    result = []
    for bar in bars:
        day = str(bar.get("date"))[:10]
        close = bar.get("close")
        if day in nav and close:
            result.append({"date": day, "close": float(close), "nav": nav[day],
                           "premium": round((float(close) / nav[day] - 1) * 100, 2)})
    return sorted(result, key=lambda row: row["date"])


def build_report(db_path: str | Path, daily_bars: Sequence[dict] | None = None, day: str | None = None,
                 now: datetime | None = None) -> dict[str, Any]:
    path = Path(db_path)
    now = now or datetime.now(CN_TZ)
    meta = [{"symbol": s, "label": label, "group": group, "weight": weight} for s, label, group, weight in FACTORS]
    if not path.exists():
        return {"available": False, "message": "尚未开始记录：请先运行 scripts.run_etf_recorder", "factors_meta": meta}

    with _connect(path) as conn:
        day = day or conn.execute("SELECT MAX(substr(observed_at, 1, 10)) FROM quotes WHERE symbol=?",
                                  (TARGET,)).fetchone()[0]
        nav_rows = [dict(r) for r in conn.execute(
            "SELECT date, nav, pct_change FROM nav_history WHERE fund_code='513310' ORDER BY date")]
        last_observed = conn.execute("SELECT MAX(observed_at) FROM quotes").fetchone()[0]
        if not day:
            return {"available": False, "message": "记录文件中还没有 513310 行情", "factors_meta": meta}
        start = day
        end = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM quotes WHERE observed_at >= ? AND observed_at < ? ORDER BY observed_at", (start, end))]

    latest: dict[str, dict] = {}
    minute_target: dict[str, dict] = {}
    minute_factor: dict[str, dict[str, float]] = {}
    for row in rows:
        symbol, minute = row["symbol"], row["observed_at"][11:16]
        latest[symbol] = row
        if row.get("pct_change") is not None:
            minute_factor.setdefault(symbol, {})[minute] = row["pct_change"]
        if symbol == TARGET:
            minute_target[minute] = row
            if row.get("iopv") and row.get("nav"):
                minute_factor.setdefault("iopv", {})[minute] = round((row["iopv"] / row["nav"] - 1) * 100, 3)

    intraday = [{
        "t": minute, "price": r["price"], "iopv": r["iopv"], "premium": r["premium_pct"],
        "bid1": r["bid1"], "ask1": r["ask1"], "amount": r["amount"],
    } for minute, r in sorted(minute_target.items())]
    factors = {symbol: [{"t": t, "v": v} for t, v in sorted(points.items())] for symbol, points in minute_factor.items()}

    def age(row: dict | None) -> float | None:
        if not row:
            return None
        try:
            return round((now - datetime.fromisoformat(row["observed_at"])).total_seconds(), 1)
        except ValueError:
            return None

    target = latest.get(TARGET)
    if target and target.get("iopv") and target.get("nav"):
        latest["iopv"] = {**target, "symbol": "iopv", "price": target["iopv"],
                          "pct_change": round((target["iopv"] / target["nav"] - 1) * 100, 3)}
    latest_rows = []
    for item in meta:
        row = latest.get(item["symbol"])
        latest_rows.append({**item, **({k: row.get(k) for k in ("price", "pct_change", "observed_at")}
                                       if row else {}),
                            "source_time": _beijing_time(row.get("source_time")) if row else None,
                            "age_seconds": age(row)})

    history = daily_premiums(nav_rows, daily_bars or [])
    past = [r["premium"] for r in history if r["date"] < day]
    day_premiums = [p["premium"] for p in intraday if p["premium"] is not None]
    current = target.get("premium_pct") if target else None
    spread = None
    if target and target.get("bid1") and target.get("ask1"):
        spread = round(target["ask1"] - target["bid1"], 4)

    last_age = None
    if last_observed:
        try:
            last_age = round((now - datetime.fromisoformat(last_observed)).total_seconds(), 1)
        except ValueError:
            pass
    return {
        "available": True,
        "date": day,
        "generated_at": now.isoformat(),
        "status": {"last_observed_at": last_observed, "age_seconds": last_age,
                   "recording": last_age is not None and last_age <= STALE_SECONDS, "rows": len(rows)},
        "target": {k: target.get(k) for k in ("name", "price", "prev_close", "pct_change", "iopv", "premium_pct",
                                              "nav", "bid1", "ask1", "bid1_volume", "ask1_volume", "amount",
                                              "volume", "source_time")} | {"spread": spread} if target else None,
        "premium_stats": {
            "current": current,
            "day_min": min(day_premiums) if day_premiums else None,
            "day_max": max(day_premiums) if day_premiums else None,
            "hist_days": len(past),
            "hist_mean": round(sum(past) / len(past), 2) if past else None,
            "hist_min": min(past) if past else None,
            "hist_max": max(past) if past else None,
            "hist_percentile": _percentile(past, current),
        },
        "intraday": intraday,
        "factors": factors,
        "factors_meta": meta,
        "holdings_as_of": HOLDINGS_AS_OF,
        "latest": latest_rows,
        "daily_premium": history[-60:],
        "stale_seconds": STALE_SECONDS,
    }
