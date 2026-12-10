from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import math
import threading
import time
from pathlib import Path
from typing import Any

import requests

from app.market_schedule import AShareMarketSchedule
from data.index_regime import completed_session
from features.index_regime import IndexRegimeConfig, calculate_index_history, calculate_intraday_index_history, normalize_bars
from features.technical import attach_technical, bars_with_volume


# The list covers the main broad-market, style and sector ETFs. Keep codes
# explicit so an unavailable vendor symbol is reported per row without
# substituting a different asset.
ETF_UNIVERSE = (
    # 宽基、蓝筹与红利
    ("510050", "上证50ETF", "大盘蓝筹"),
    ("510300", "沪深300ETF", "大盘宽基"),
    ("510180", "上证180ETF", "大盘宽基"),
    ("510500", "中证500ETF", "中盘宽基"),
    ("512100", "中证1000ETF", "小盘宽基"),
    ("510880", "红利ETF", "红利"),
    ("159915", "创业板ETF", "创业板"),
    ("159949", "创业板50ETF", "创业板"),
    ("588000", "科创50ETF", "科创板"),
    # 科技、人工智能与传媒
    ("512760", "芯片ETF", "半导体"),
    ("159995", "芯片ETF", "半导体"),
    ("512480", "半导体ETF", "半导体"),
    ("159819", "人工智能ETF", "人工智能"),
    ("515070", "AI ETF", "人工智能"),
    ("515050", "5GETF", "通信"),
    ("159869", "游戏ETF", "传媒游戏"),
    ("512980", "传媒ETF", "传媒游戏"),
    # 消费、医药与先进制造
    ("512690", "酒ETF", "消费"),
    ("159928", "消费ETF", "消费"),
    ("515650", "消费50ETF", "消费"),
    ("515170", "食品饮料ETF", "食品饮料"),
    # 农业、粮食与养殖链
    ("159825", "农业ETF", "农业"),
    ("159698", "粮食ETF", "粮食"),
    ("159865", "养殖ETF", "养殖"),
    ("159985", "豆粕ETF", "农产品"),
    ("512010", "医药ETF", "医药"),
    ("512170", "医疗ETF", "医药"),
    ("516110", "汽车ETF", "汽车"),
    ("159996", "家电ETF", "家电"),
    ("159766", "旅游ETF", "旅游"),
    # 新能源、资源与周期
    ("515030", "新能源车ETF", "新能源"),
    ("516160", "新能源ETF", "新能源"),
    ("515790", "光伏ETF", "新能源"),
    ("159755", "电池ETF", "新能源"),
    ("512400", "有色金属ETF", "有色金属"),
    ("516780", "稀土ETF", "有色金属"),
    ("515220", "煤炭ETF", "煤炭"),
    ("159611", "电力ETF", "电力"),
    # 金融、军工、地产与基建
    ("512660", "军工ETF", "军工"),
    ("512670", "国防军工ETF", "军工"),
    ("159227", "航空航天ETF", "航空航天"),
    ("512880", "证券ETF", "金融"),
    ("512000", "券商ETF", "金融"),
    ("512800", "银行ETF", "金融"),
    ("512200", "房地产ETF", "地产"),
    ("516950", "基建ETF", "基建"),
)


def _symbol(code: str) -> str:
    return ("sh" if str(code).startswith(("5", "6")) else "sz") + str(code).zfill(6)


def _num(value: Any) -> float:
    try:
        value = float(value)
        return value if math.isfinite(value) else 0.0
    except (TypeError, ValueError):
        return 0.0


class TencentETFProvider:
    def __init__(self, daily_count: int = 640, intraday_count: int = 640, timeout: float = 6.0, session=None):
        self.daily_count = max(80, min(640, int(daily_count)))
        self.intraday_count = max(240, min(640, int(intraday_count)))
        self.timeout = timeout
        # Reuse one connection pool for the 46 ETF requests. Creating and
        # closing a session per request makes the fallback source prone to
        # intermittent disconnects when the universe is fetched in parallel.
        self.session = session or requests.Session()
        self._daily_lock = threading.Lock()

    def _get(self, url: str, param: str):
        session = self.session or requests.Session()
        try:
            response = session.get(url, params={"param": param}, headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"}, timeout=self.timeout)
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or payload.get("code", 0) not in (0, None):
                raise ValueError(f"Tencent ETF API error: {payload.get('code') if isinstance(payload, dict) else 'invalid'}")
            return payload
        finally:
            if self.session is None:
                session.close()

    @staticmethod
    def _eastmoney_secid(code: str) -> str:
        # Eastmoney uses market 1 for Shanghai and 0 for Shenzhen.
        return f"{'1' if str(code).startswith(('5', '6')) else '0'}.{str(code).zfill(6)}"

    def _eastmoney_daily(self, code: str) -> list[dict]:
        """Fetch ETF daily bars from Eastmoney's public history endpoint.

        The endpoint returns comma separated rows in ``data.klines``:
        date, open, close, high, low, volume, amount, ... .  Keep this
        parser deliberately strict so an error payload cannot be accepted as
        historical evidence.
        """
        session = self.session or requests.Session()
        try:
            response = session.get(
                "https://push2his.eastmoney.com/api/qt/stock/kline/get",
                params={
                    "secid": self._eastmoney_secid(code),
                    "klt": "101",  # daily
                    "fqt": "1",  # forward adjusted
                    "end": "20500101",
                    "lmt": str(self.daily_count),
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
                raise ValueError("Eastmoney ETF API error")
            data = payload.get("data")
            if not isinstance(data, dict):
                raise ValueError("Eastmoney ETF API returned no data")
            returned_code = data.get("code")
            if returned_code is not None and str(returned_code).zfill(6) != str(code).zfill(6):
                raise ValueError("Eastmoney ETF API returned mismatched symbol")
            rows = []
            for item in (data.get("klines") or []):
                if isinstance(item, str):
                    values = item.split(",")
                elif isinstance(item, (list, tuple)):
                    values = list(item)
                else:
                    continue
                if len(values) < 6:
                    raise ValueError("malformed Eastmoney daily bar")
                try:
                    close = float(values[2])
                    high = float(values[3])
                    low = float(values[4])
                    if close <= 0 or high <= 0 or low <= 0:
                        raise ValueError("invalid Eastmoney daily bar")
                    rows.append({
                        "date": str(values[0])[:10], "open": values[1],
                        "close": values[2], "high": values[3], "low": values[4],
                        "volume": values[5],
                    })
                except (TypeError, ValueError) as exc:
                    raise ValueError("invalid Eastmoney daily bar") from exc
            if rows:
                return bars_with_volume(rows)[-self.daily_count:]
            raise RuntimeError(f"Eastmoney ETF API returned no daily bars for {code}")
        finally:
            if self.session is None:
                session.close()

    def _sina_daily(self, code: str) -> list[dict]:
        """Fallback daily bars from Sina's public JSON K-line endpoint."""
        session = self.session or requests.Session()
        try:
            response = session.get(
                "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData",
                params={"symbol": _symbol(code), "scale": "240", "ma": "5", "datalen": str(self.daily_count)},
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
            rows = []
            for item in payload if isinstance(payload, list) else []:
                if not isinstance(item, dict):
                    continue
                rows.append({"date": str(item.get("day", ""))[:10], "open": item.get("open"),
                             "close": item.get("close"), "high": item.get("high"),
                             "low": item.get("low"), "volume": item.get("volume", 0)})
            if not rows:
                raise RuntimeError(f"Sina ETF API returned no daily bars for {code}")
            return bars_with_volume(rows)[-self.daily_count:]
        finally:
            if self.session is None:
                session.close()

    def _daily_with_source_unlocked(self, code: str) -> tuple[list[dict], str]:
        symbol = _symbol(code)
        errors = []
        # Eastmoney is currently the more reliable ETF daily endpoint. Keep
        # Tencent as a fallback because its adjusted series is still useful
        # when available.
        try:
            return self._eastmoney_daily(code), "eastmoney_etf_daily"
        except (requests.RequestException, ValueError, TypeError, KeyError, RuntimeError) as exc:
            errors.append(str(exc))
        for host in ("ifzq.gtimg.cn", "web.ifzq.gtimg.cn"):
            try:
                payload = self._get(f"https://{host}/appstock/app/fqkline/get", f"{symbol},day,,,{self.daily_count},qfq")
                stock = (payload.get("data") or {}).get(symbol) or {}
                raw = stock.get("qfqday") or stock.get("day") or []
                rows = [{"date": x[0], "open": x[1], "close": x[2], "high": x[3], "low": x[4], "volume": x[5] if len(x) > 5 else 0} for x in raw if isinstance(x, list) and len(x) >= 5]
                if rows:
                    normalize_bars(rows)
                    return rows, "tencent_etf_daily"
            except (requests.RequestException, ValueError, TypeError, KeyError) as exc:
                errors.append(str(exc))
        try:
            return self._sina_daily(code), "sina_etf_daily"
        except (requests.RequestException, ValueError, TypeError, KeyError, RuntimeError) as exc:
            errors.append(str(exc))
        raise RuntimeError(f"ETF daily unavailable for {code}: {'; '.join(errors)}")

    def daily_with_source(self, code: str) -> tuple[list[dict], str]:
        # Serialize daily history calls because the public vendor endpoint
        # intermittently closes concurrent connections for this route.
        with self._daily_lock:
            return self._daily_with_source_unlocked(code)

    def daily(self, code: str) -> list[dict]:
        rows, _ = self.daily_with_source(code)
        return rows

    def intraday(self, code: str, now: datetime | None = None) -> list[dict]:
        symbol = _symbol(code)
        payload = self._get("https://ifzq.gtimg.cn/appstock/app/kline/mkline", f"{symbol},m5,,,{self.intraday_count}")
        raw = ((payload.get("data") or {}).get(symbol) or {}).get("m5") or []
        groups: dict[str, list[dict]] = {}
        current = now.replace(tzinfo=None) if now and now.tzinfo else now
        for item in raw:
            if not isinstance(item, list) or len(item) < 5:
                continue
            try:
                stamp = datetime.strptime(str(item[0]), "%Y%m%d%H%M")
                if current and stamp > current.replace(second=0, microsecond=0):
                    continue
                row = {"date": stamp.isoformat(), "open": _num(item[1]), "close": _num(item[2]), "high": _num(item[3]), "low": _num(item[4])}
                if min(row["open"], row["close"], row["low"]) <= 0 or row["high"] < max(row["open"], row["close"], row["low"]):
                    continue
                groups.setdefault(stamp.replace(minute=0, second=0, microsecond=0).isoformat(), []).append(row)
            except (TypeError, ValueError):
                continue
        result = []
        for key, items in sorted(groups.items()):
            items.sort(key=lambda x: x["date"])
            result.append({"date": key, "open": items[0]["open"], "close": items[-1]["close"], "high": max(x["high"] for x in items), "low": min(x["low"] for x in items)})
        if not result:
            raise RuntimeError(f"ETF intraday unavailable for {code}")
        return result


class ETFRegimeService:
    def __init__(self, provider=None, ttl_seconds: int = 600, schedule=None, cache_path: str | Path | None = None):
        self.provider = provider or TencentETFProvider()
        self.ttl_seconds = max(60, int(ttl_seconds))
        self.schedule = schedule or AShareMarketSchedule()
        self._cache = None
        self._checked = 0.0
        self._lock = threading.Lock()
        self.cache_path = Path(cache_path) if cache_path else None

    def _read_disk_cache(self) -> dict:
        if not self.cache_path or not self.cache_path.exists():
            return {}
        try:
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
            return payload if isinstance(payload, dict) else {}
        except (OSError, ValueError, TypeError):
            return {}

    def _write_disk_cache(self, payload: dict) -> None:
        if not self.cache_path:
            return
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_suffix(self.cache_path.suffix + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.cache_path)
        except OSError:
            return

    @staticmethod
    def _rank(row: dict) -> tuple:
        if row.get("quality") != "fresh":
            return (2, 999, 999)
        current = row.get("intraday") if (row.get("intraday") or {}).get("quality") == "provisional" else row
        # Lower D-K is closer to a bullish cross. A low K/D pair is preferred
        # because a cross after an overbought run is not an attractive entry.
        gap = _num(current.get("d")) - _num(current.get("k"))
        proximity = abs(gap)
        low_bonus = max(0.0, 30.0 - min(_num(current.get("k")), _num(current.get("d"))))
        confirmed = 0 if current.get("golden_cross") else 1
        return (0, 0 if current.get("golden_cross") else 1, round(proximity + low_bonus * 0.15, 4), confirmed)

    def fetch(self) -> dict:
        now = datetime.now(self.schedule.timezone)
        expected = completed_session(now, self.schedule).isoformat()
        if (self._cache and time.monotonic() - self._checked < self.ttl_seconds
                and self._cache.get("expected_date") == expected):
            return self._cache
        config = IndexRegimeConfig()
        disk_cache = self._read_disk_cache()
        previous = {row.get("code"): row for row in (self._cache or {}).get("etfs", [])}
        previous.update({row.get("code"): row for row in disk_cache.get("etfs", []) if row.get("code")})

        def one(spec):
            code, name, sector = spec
            row = {"code": code, "name": name, "sector": sector, "quality": "unavailable", "source": "tencent_etf"}
            old = previous.get(code) or {}
            try:
                daily_fetch = getattr(self.provider, "daily_with_source", None)
                if callable(daily_fetch):
                    fetched_daily, daily_source = daily_fetch(code)
                else:
                    fetched_daily, daily_source = self.provider.daily(code), "custom_etf_daily"
                raw_daily = bars_with_volume(fetched_daily)
                daily = bars_with_volume(raw_daily, completed_session(now, self.schedule))
                history = calculate_index_history(daily, config)
                state = history[-1]
                row.update(state, history=history[-360:], quality="fresh" if state.get("date") == expected else "stale", source=daily_source)
                attach_technical(row, daily, expected)
                if raw_daily and raw_daily[-1]["date"] > expected:
                    provisional_history = calculate_index_history(raw_daily, config)
                    if provisional_history and provisional_history[-1]["date"] == raw_daily[-1]["date"]:
                        row["daily_provisional"] = {
                            **provisional_history[-1], "quality": "provisional",
                            "source": daily_source, "timeframe": "日线预估",
                            "fetched_at": now.isoformat(),
                        }
            except Exception as exc:
                if old.get("history"):
                    row = {**old, "code": code, "name": name, "sector": sector,
                           "quality": "cached", "error": str(exc)}
                else:
                    row["error"] = str(exc)
            try:
                history = calculate_intraday_index_history(self.provider.intraday(code, now), config)
                intraday = history[-1]
                row["intraday"] = {**intraday, "history": history[-180:], "quality": "provisional", "source": "tencent_etf_60m", "timeframe": "60m", "fetched_at": now.isoformat()}
            except Exception as exc:
                row["intraday"] = {"quality": "unavailable", "error": str(exc)}
            return attach_technical(row, expected=expected)

        # ETF vendors rate-limit bursty history requests. Four workers keeps
        # the dashboard responsive while avoiding a batch-wide fallback to
        # the previous cache when the provider rejects eight simultaneous
        # requests.
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(one, ETF_UNIVERSE))
        rows.sort(key=self._rank)
        for idx, row in enumerate(rows, 1):
            row["rank"] = idx
            current = row.get("intraday") if (row.get("intraday") or {}).get("quality") == "provisional" else row
            gap = _num(current.get("d")) - _num(current.get("k"))
            row["cross_gap"] = round(gap, 2) if row.get("quality") == "fresh" else None
            row["rank_timeframe"] = "盘中60分钟" if current is not row else "日线"
            row["signal"] = "已金叉" if current.get("golden_cross") else "接近金叉" if row.get("quality") == "fresh" and gap > 0 and gap <= 8 else "等待确认"
        result = {"as_of": now.isoformat(), "expected_date": expected, "source": "tencent", "method": "日线与盘中60分钟分别计算KDJ；排序优先低位金叉，其次按D-K间距和K/D所处位置。接近金叉仅代表观察优先级，不是买入信号。", "etfs": rows}
        with self._lock:
            self._cache, self._checked = result, time.monotonic()
        self._write_disk_cache(result)
        return result
