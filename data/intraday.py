from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import requests

from .normalizer import market_for, normalize_code

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class IntradayMetrics:
    code: str
    source: str
    count: int
    trade_date: str | None
    last_time: str | None
    last_price: float
    vwap: float
    ret_from_open: float
    ret_5bars: float
    volume_ratio: float
    position: float
    trend_score: float
    risk_score: float
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "intraday_source": self.source,
            "intraday_quality": "live" if self.count > 0 else "unavailable",
            "intraday_count": self.count,
            "intraday_trade_date": self.trade_date,
            "intraday_last_time": self.last_time,
            "intraday_last_price": self.last_price,
            "intraday_vwap": self.vwap,
            "intraday_ret_from_open": self.ret_from_open,
            "intraday_ret_5bars": self.ret_5bars,
            "intraday_volume_ratio": self.volume_ratio,
            "intraday_position": self.position,
            "intraday_trend_score": self.trend_score,
            "intraday_risk_score": self.risk_score,
            "intraday_error": self.error,
        }


def _number(value: Any, default: float = 0.0) -> float:
    try:
        return float(value) if value not in (None, "", "-") else default
    except (TypeError, ValueError):
        return default


def _trade_date(value: Any) -> str | None:
    """Return YYYY-MM-DD from Tencent minute timestamps."""
    text = str(value or "").strip()
    digits = re.sub(r"\D", "", text)
    if len(digits) >= 8:
        try:
            return datetime.strptime(digits[:8], "%Y%m%d").date().isoformat()
        except ValueError:
            pass
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return None


def latest_trade_date_rows(rows: list[dict[str, Any]]) -> tuple[str | None, list[dict[str, Any]]]:
    """Keep only the newest trading date; retain undated fixtures as-is."""
    dated = [(row, _trade_date(row.get("time"))) for row in rows]
    dates = [date for _, date in dated if date]
    if not dates:
        return None, rows
    latest = max(dates)
    return latest, [row for row, date in dated if date == latest]


def calculate_intraday_metrics(code: str, rows: list[dict[str, Any]], source: str = "tencent_mkline") -> IntradayMetrics:
    rows = [row for row in rows if _number(row.get("close")) > 0]
    trade_date, rows = latest_trade_date_rows(rows)
    closes = [_number(row.get("close")) for row in rows]
    opens = [_number(row.get("open")) for row in rows]
    highs = [_number(row.get("high")) for row in rows]
    lows = [_number(row.get("low")) for row in rows]
    volumes = [_number(row.get("volume")) for row in rows]
    last = closes[-1] if closes else 0.0
    first_open = next((value for value in opens if value > 0), last)
    high = max(highs, default=last)
    low = min(value for value in lows if value > 0) if any(value > 0 for value in lows) else last
    total_volume = sum(volumes)
    vwap = sum(close * volume for close, volume in zip(closes, volumes)) / total_volume if total_volume else last
    baseline = sum(volumes[:-5]) / max(1, len(volumes[:-5])) if len(volumes) > 10 else sum(volumes) / max(1, len(volumes))
    recent = sum(volumes[-5:]) / max(1, min(5, len(volumes)))
    volume_ratio = recent / baseline if baseline > 0 else 1.0
    position = (last - low) / (high - low) if high > low else 0.5
    ret_open = (last / first_open - 1) * 100 if first_open else 0.0
    ret_5 = (last / closes[-6] - 1) * 100 if len(closes) >= 6 and closes[-6] else 0.0
    trend = 50.0 + max(-20.0, min(20.0, ret_open * 8.0))
    if last >= vwap > 0:
        trend += 15
    if len(closes) >= 3 and closes[-1] >= closes[-2] >= closes[-3]:
        trend += 15
    risk = 0.0
    if position >= 0.92:
        risk += 15
    if ret_5 >= 3:
        risk += 15
    if volume_ratio >= 4:
        risk += 15
    return IntradayMetrics(
        code=normalize_code(code), source=source, count=len(rows), trade_date=trade_date,
        last_time=str(rows[-1].get("time")) if rows else None,
        last_price=round(last, 4), vwap=round(vwap, 4),
        ret_from_open=round(ret_open, 3), ret_5bars=round(ret_5, 3),
        volume_ratio=round(volume_ratio, 3), position=round(max(0.0, min(1.0, position)), 3),
        trend_score=round(max(0.0, min(100.0, trend)), 2),
        risk_score=round(max(0.0, min(100.0, risk)), 2),
    )


class TencentIntradayProvider:
    """Fetch Tencent's live 1-minute bars for the current trading session."""

    def __init__(self, count: int = 240, timeout: float = 8.0, session: requests.Session | None = None) -> None:
        self.count = max(30, min(count, 640))
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://gu.qq.com/",
        })

    def fetch(self, code: str) -> IntradayMetrics:
        code = normalize_code(code)
        symbol = f"{market_for(code)}{code}"
        last_error: Exception | None = None
        for scheme in ("https", "http"):
            try:
                response = self.session.get(
                    f"{scheme}://ifzq.gtimg.cn/appstock/app/kline/mkline",
                    params={"param": f"{symbol},m1,,,{self.count}"},
                    timeout=self.timeout,
                )
                response.raise_for_status()
                payload = response.json()
                data = payload.get("data") if isinstance(payload, dict) else None
                stock = data.get(symbol) if isinstance(data, dict) else None
                raw_rows = stock.get("m1", []) if isinstance(stock, dict) else []
                rows = []
                for item in raw_rows:
                    if not isinstance(item, list) or len(item) < 6:
                        continue
                    rows.append({
                        "time": item[0], "open": item[1], "close": item[2],
                        "high": item[3], "low": item[4], "volume": item[5],
                    })
                if rows:
                    return calculate_intraday_metrics(code, rows)
                last_error = RuntimeError(f"Tencent minute K-line returned no rows: {symbol}")
            except (requests.RequestException, ValueError, TypeError, RuntimeError) as exc:
                last_error = exc
                logger.debug("Tencent intraday endpoint failed (%s): %s", scheme, exc)
        raise RuntimeError(f"Tencent intraday unavailable for {code}: {last_error}") from last_error
