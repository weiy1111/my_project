from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import requests

from .normalizer import market_for, normalize_code

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class KlineMetrics:
    code: str
    source: str
    count: int
    last_date: str | None
    close: float
    ma5: float
    ma10: float
    ma20: float
    ma60: float
    ret5: float
    ret20: float
    rsi14: float
    volume_ratio: float
    trend_score: float
    risk_score: float
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "kline_source": self.source,
            "kline_quality": "live" if self.count > 0 else "unavailable",
            "kline_count": self.count,
            "kline_last_date": self.last_date,
            "close": self.close,
            "ma5": self.ma5,
            "ma10": self.ma10,
            "ma20": self.ma20,
            "ma60": self.ma60,
            "ret5": self.ret5,
            "ret20": self.ret20,
            "rsi14": self.rsi14,
            "volume_ratio": self.volume_ratio,
            "kline_trend_score": self.trend_score,
            "kline_risk_score": self.risk_score,
            "kline_error": self.error,
        }


def _number(value: Any, default: float = 0.0) -> float:
    try:
        if value in (None, "", "-"):
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def calculate_metrics(code: str, rows: list[dict[str, Any]], source: str = "tencent") -> KlineMetrics:
    rows = [row for row in rows if _number(row.get("close")) > 0]
    closes = [_number(row.get("close")) for row in rows]
    volumes = [_number(row.get("volume")) for row in rows]
    close = closes[-1] if closes else 0.0

    def ma(period: int) -> float:
        return _mean(closes[-period:]) if closes else 0.0

    ret5 = (close / closes[-6] - 1) * 100 if len(closes) >= 6 and closes[-6] else 0.0
    ret20 = (close / closes[-21] - 1) * 100 if len(closes) >= 21 and closes[-21] else 0.0
    changes = [closes[idx] - closes[idx - 1] for idx in range(1, len(closes))]
    gains = [max(change, 0.0) for change in changes[-14:]]
    losses = [max(-change, 0.0) for change in changes[-14:]]
    avg_gain = _mean(gains)
    avg_loss = _mean(losses)
    rsi = 100.0 if avg_loss == 0 and avg_gain > 0 else 50.0 if avg_loss == 0 else 100 - 100 / (1 + avg_gain / avg_loss)
    vol5 = _mean(volumes[-5:])
    vol20 = _mean(volumes[-20:])
    volume_ratio = vol5 / vol20 if vol20 else 1.0
    ma5, ma10, ma20, ma60 = ma(5), ma(10), ma(20), ma(60)
    trend = 45.0
    if close >= ma20 > 0:
        trend += 20
    if ma5 >= ma10 >= ma20 > 0:
        trend += 20
    if ma20 >= ma60 > 0:
        trend += 10
    trend += max(-10.0, min(10.0, ret20))
    risk = 0.0
    if close < ma20 and ma20 > 0:
        risk += 25
    if rsi >= 75:
        risk += 30
    elif rsi >= 68:
        risk += 15
    if ret5 >= 15:
        risk += 25
    if volume_ratio > 4:
        risk += 15
    return KlineMetrics(
        code=normalize_code(code), source=source, count=len(rows),
        last_date=str(rows[-1].get("date")) if rows else None,
        close=round(close, 4), ma5=round(ma5, 4), ma10=round(ma10, 4),
        ma20=round(ma20, 4), ma60=round(ma60, 4), ret5=round(ret5, 3),
        ret20=round(ret20, 3), rsi14=round(rsi, 3), volume_ratio=round(volume_ratio, 3),
        trend_score=round(max(0.0, min(100.0, trend)), 2),
        risk_score=round(max(0.0, min(100.0, risk)), 2),
    )


class TencentDailyKlineProvider:
    # While every Tencent endpoint is failing (e.g. WAF/rate limiting), skip
    # the chain for this many seconds and go straight to the fallback sources.
    TENCENT_BACKOFF_SECONDS = 600.0

    def __init__(self, count: int = 80, timeout: float = 8.0, session: requests.Session | None = None) -> None:
        self.count = max(30, min(count, 240))
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update({
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
            "Accept": "application/json, text/plain, */*",
            "Referer": "https://gu.qq.com/",
            "Origin": "https://gu.qq.com",
        })
        self._tencent_fail_until = 0.0

    @staticmethod
    def _endpoints() -> tuple[str, ...]:
        # Keep all fallbacks inside Tencent's public quote service.  Some
        # networks reject one host/protocol or the fqkline route temporarily.
        return (
            "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
            "http://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
            "https://ifzq.gtimg.cn/appstock/app/fqkline/get",
            "http://ifzq.gtimg.cn/appstock/app/fqkline/get",
            "https://web.ifzq.gtimg.cn/appstock/app/kline/get",
            "http://web.ifzq.gtimg.cn/appstock/app/kline/get",
        )

    @staticmethod
    def _rows(payload: Any, symbol: str) -> list[dict[str, Any]]:
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, dict):
            return []
        stock = data.get(symbol) or next(iter(data.values()), {})
        if not isinstance(stock, dict):
            return []
        raw_rows = stock.get("qfqday") or stock.get("day") or stock.get("qfq") or []
        rows = []
        for item in raw_rows:
            if not isinstance(item, list) or len(item) < 6:
                continue
            # Reject malformed/empty bars instead of treating an error payload
            # as successful historical evidence.
            try:
                close = float(item[2])
            except (TypeError, ValueError):
                continue
            if close <= 0:
                continue
            rows.append({
                "date": item[0], "open": item[1], "close": item[2],
                "high": item[3], "low": item[4], "volume": item[5],
            })
        return rows

    def fetch(self, code: str) -> KlineMetrics:
        rows, source = self.fetch_history(code)
        return calculate_metrics(code, rows, source)

    def _eastmoney_rows(self, code: str) -> list[dict[str, Any]]:
        """Fallback daily bars from Eastmoney's public history endpoint.

        Rows arrive as comma separated strings in ``data.klines``:
        date, open, close, high, low, volume, amount, ... .  The parser stays
        strict so an error payload cannot be accepted as historical evidence.
        """
        secid = f"{'1' if code.startswith(('5', '6')) else '0'}.{code}"
        response = self.session.get(
            "https://push2his.eastmoney.com/api/qt/stock/kline/get",
            params={
                "secid": secid,
                "klt": "101",  # daily
                "fqt": "1",  # forward adjusted
                "end": "20500101",
                "lmt": str(self.count),
                "fields1": "f1,f2,f3,f4,f5,f6",
                "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61",
                "ut": "fa5fd1943c7b4b1db0a96b6d4e5a3a8c",
            },
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://quote.eastmoney.com/"},
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("rc", 0) != 0:
            raise ValueError("Eastmoney kline API error")
        data = payload.get("data")
        if not isinstance(data, dict):
            raise ValueError("Eastmoney kline API returned no data")
        returned_code = data.get("code")
        if returned_code is not None and str(returned_code).zfill(6) != code:
            raise ValueError("Eastmoney kline API returned mismatched symbol")
        rows: list[dict[str, Any]] = []
        for item in data.get("klines") or []:
            values = item.split(",") if isinstance(item, str) else list(item) if isinstance(item, (list, tuple)) else None
            if values is None or len(values) < 6:
                raise ValueError("malformed Eastmoney daily bar")
            try:
                close = float(values[2])
                high = float(values[3])
                low = float(values[4])
                if close <= 0 or high <= 0 or low <= 0:
                    raise ValueError("invalid Eastmoney daily bar")
            except (TypeError, ValueError) as exc:
                raise ValueError("invalid Eastmoney daily bar") from exc
            rows.append({
                "date": str(values[0])[:10], "open": values[1],
                "close": values[2], "high": values[3], "low": values[4],
                "volume": values[5],
            })
        if not rows:
            raise RuntimeError(f"Eastmoney kline API returned no daily bars for {code}")
        return rows

    def _sina_rows(self, code: str) -> list[dict[str, Any]]:
        """Fallback daily bars from Sina's public JSON K-line endpoint."""
        response = self.session.get(
            "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData",
            params={"symbol": f"{market_for(code)}{code}", "scale": "240", "ma": "5", "datalen": str(self.count)},
            headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"},
            timeout=self.timeout,
        )
        response.raise_for_status()
        payload = response.json()
        rows: list[dict[str, Any]] = []
        for item in payload if isinstance(payload, list) else []:
            if not isinstance(item, dict):
                continue
            rows.append({"date": str(item.get("day", ""))[:10], "open": item.get("open"),
                         "close": item.get("close"), "high": item.get("high"),
                         "low": item.get("low"), "volume": item.get("volume", 0)})
        if not rows:
            raise RuntimeError(f"Sina kline API returned no daily bars for {code}")
        return rows

    def fetch_history(self, code: str) -> tuple[list[dict[str, Any]], str]:
        """Return normalized daily OHLC rows for dashboard charts and replay.

        Tencent endpoints come first; when the whole chain fails (network or
        WAF issues) fall back to Eastmoney and then Sina so the enrichment
        pipeline can still reach ``technical_core`` quality.
        """
        code = normalize_code(code)
        symbol = f"{market_for(code)}{code}"
        errors: list[str] = []
        if time.monotonic() >= self._tencent_fail_until:
            for endpoint in self._endpoints():
                try:
                    response = self.session.get(
                        endpoint,
                        params={"param": f"{symbol},day,,,{self.count},qfq"},
                        timeout=self.timeout,
                    )
                    response.raise_for_status()
                    payload = response.json()
                    rows = self._rows(payload, symbol)
                    if rows:
                        return rows, "tencent_daily"
                    last_error = RuntimeError(f"Tencent K-line endpoint returned no rows: {endpoint}")
                except (requests.RequestException, ValueError, TypeError, RuntimeError) as exc:
                    last_error = exc
                errors.append(f"tencent {endpoint}: {last_error}")
                logger.debug("Tencent daily K-line endpoint failed (%s): %s", endpoint, last_error)
            # Every endpoint failed; skip the chain briefly so blocked hosts
            # do not burn a full sweep on every symbol and cycle.
            self._tencent_fail_until = time.monotonic() + self.TENCENT_BACKOFF_SECONDS
        for source, fetch in (("eastmoney_daily", self._eastmoney_rows), ("sina_daily", self._sina_rows)):
            try:
                rows = fetch(code)
                if rows:
                    return rows, source
                errors.append(f"{source}: returned no rows")
            except (requests.RequestException, ValueError, TypeError, RuntimeError) as exc:
                errors.append(f"{source}: {exc}")
                logger.debug("Fallback daily K-line failed (%s) for %s: %s", source, code, exc)
        raise RuntimeError(f"Daily K-line unavailable for {code}: {'; '.join(errors)}") from None
