from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, time, timedelta
import math
import threading
import time as clock

import requests

from features.market_phase import number
from features.technical import attach_technical

from app.market_schedule import AShareMarketSchedule
from features.index_regime import (
    INDEXES, IndexRegimeConfig,
    calculate_index_history, combine_index_regime, combine_intraday_regime, index_state, normalize_bars, intraday_index_state,
)


# Display-only index. It is intentionally excluded from the four-index
# composite weights, but receives the same daily and 60-minute calculations
# for the main dashboard history chart.
AUXILIARY_INDEXES = (("sz399001", "深证成指", 0.0),)
ALL_DISPLAY_INDEXES = INDEXES + AUXILIARY_INDEXES


def completed_session(now: datetime, schedule: AShareMarketSchedule):
    local = schedule.localize(now)
    day = local.date()
    # Allow the vendor five minutes to finalize the bar.
    if local.time() < time(15, 5):
        day -= timedelta(days=1)
    while not schedule.is_trading_day(day):
        day -= timedelta(days=1)
    return day


def daily_provisional_from_intraday(closed_bars: list[dict], intraday_bars: list[dict],
                                    now: datetime, schedule: AShareMarketSchedule,
                                    config: IndexRegimeConfig | None = None,
                                    source: str = "intraday") -> dict | None:
    """Build today's unfinished daily KDJ bar when the daily vendor is stale.

    Some index daily endpoints only publish the previous close during market
    hours. The 60-minute stream already contains today's OHLC, so aggregate
    those bars into one temporary daily candle and calculate KDJ against the
    confirmed daily history. This result is kept in ``daily_provisional`` and
    never replaces the closed daily series.
    """
    local_now = schedule.localize(now)
    today = local_now.date().isoformat()
    if (not schedule.is_trading_day(local_now) or
            not time(9, 30) <= local_now.time() < time(15, 5)):
        return None
    session = [bar for bar in (intraday_bars or [])
               if str(bar.get("date") or bar.get("time") or "")[:10] == today]
    if not session or not closed_bars:
        return None
    try:
        session = sorted(session, key=lambda bar: str(bar.get("date") or bar.get("time") or ""))
        closed_bars = normalize_bars(closed_bars)
        if (len(closed_bars) < (config or IndexRegimeConfig()).minimum_bars or
                closed_bars[-1]["date"] != completed_session(now, schedule).isoformat()):
            return None
        # Hour bucket labels such as 10:00 are not quote timestamps. Keep
        # the original five-minute stamps to prove coverage since the open.
        stamps = sorted({schedule.localize(datetime.fromisoformat(stamp))
                         for bar in session for stamp in bar.get("sample_times", [])})
        if not stamps or any(stamp.date() != local_now.date() or stamp > local_now for stamp in stamps):
            return None
        last = stamps[-1]
        freshness_time = local_now
        if time(11, 30) <= local_now.time() < time(13):
            freshness_time = local_now.replace(hour=11, minute=30, second=0, microsecond=0)
        if not 0 <= (freshness_time - last).total_seconds() <= 1800:
            return None
        # Five-minute candle timestamps denote interval ends. Require every
        # expected candle from 09:35; 09:30 (if supplied) is optional.
        expected_stamps = []
        for start, end in ((time(9, 35), time(11, 30)), (time(13, 5), time(15))):
            cursor = datetime.combine(local_now.date(), start, tzinfo=schedule.timezone)
            stop = datetime.combine(local_now.date(), end, tzinfo=schedule.timezone)
            while cursor <= min(last, stop):
                expected_stamps.append(cursor)
                cursor += timedelta(minutes=5)
        if not expected_stamps or not set(expected_stamps).issubset(stamps):
            return None
        values = {key: [float(bar[key]) for bar in session] for key in ("open", "high", "low", "close")}
        for i in range(len(session)):
            o, h, l, c = (values[key][i] for key in ("open", "high", "low", "close"))
            if not all(math.isfinite(v) and v > 0 for v in (o, h, l, c)) or not l <= min(o, c) <= max(o, c) <= h:
                return None
        current = {
            "date": today,
            "open": values["open"][0],
            "high": max(values["high"]),
            "low": min(values["low"]),
            "close": values["close"][-1],
        }
        if not (current["low"] > 0 and current["high"] >= max(current["open"], current["close"], current["low"])):
            return None
        history = calculate_index_history([*closed_bars, current][-320:], config)
        if not history or history[-1].get("date") != today:
            return None
        return {
            **history[-1], "quality": "provisional", "source": source,
            "timeframe": "日线预估", "fetched_at": local_now.isoformat(),
            "quote_time": last.isoformat(), "ohlc": current,
        }
    except (TypeError, ValueError, KeyError, OverflowError):
        return None


class TencentIndexDailyProvider:
    """Explicit exchange symbols: sh000001 must never become sz000001."""
    def __init__(self, count=320, timeout=6, session=None):
        self.count = max(240, min(1200, int(count)))
        self.timeout = timeout
        self.session = session

    @staticmethod
    def _eastmoney_secid(symbol: str) -> str:
        market, code = symbol[:2], symbol[2:]
        return f"{'1' if market == 'sh' else '0'}.{code}"

    def _eastmoney_history(self, symbol: str):
        session = self.session or requests.Session()
        try:
            response = session.get(
                "https://push2his.eastmoney.com/api/qt/stock/kline/get",
                params={
                    "secid": self._eastmoney_secid(symbol), "klt": "101", "fqt": "1",
                    "end": "20500101", "lmt": str(self.count),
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
                raise ValueError("Eastmoney index API error")
            data = payload.get("data")
            if not isinstance(data, dict):
                raise ValueError("Eastmoney index API returned no data")
            returned_code = data.get("code")
            if returned_code is not None and str(returned_code).zfill(6) != symbol[2:]:
                raise ValueError("Eastmoney index API returned mismatched symbol")
            rows = []
            for item in data.get("klines") or []:
                values = item.split(",") if isinstance(item, str) else list(item) if isinstance(item, (list, tuple)) else []
                if len(values) < 5:
                    raise ValueError("malformed Eastmoney index bar")
                rows.append(dict(zip(("date", "open", "close", "high", "low"), values[:5])))
                rows[-1]["volume"] = number(values[5]) if len(values) > 5 else None
            if not rows:
                raise ValueError(f"no daily bars for {symbol}")
            normalize_bars(rows)
            return rows, "eastmoney_index_daily"
        finally:
            if self.session is None:
                session.close()

    def _sina_history(self, symbol: str):
        session = self.session or requests.Session()
        try:
            response = session.get(
                "https://money.finance.sina.com.cn/quotes_service/api/json_v2.php/CN_MarketData.getKLineData",
                params={"symbol": symbol, "scale": "240", "ma": "no", "datalen": str(self.count)},
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://finance.sina.com.cn/"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, list) or not payload:
                raise ValueError(f"Sina index API returned no daily bars for {symbol}")
            rows = []
            for item in payload:
                if not isinstance(item, dict):
                    raise ValueError("malformed Sina index bar")
                rows.append({"date": item["day"], **{
                    key: item[key] for key in ("open", "close", "high", "low")
                }, "volume": number(item.get("volume"))})
            volumes = {row["date"]: row["volume"] for row in rows}
            return [{**row, "volume": volumes.get(row["date"])}
                    for row in normalize_bars(rows)[-self.count:]], "sina_index_daily"
        finally:
            if self.session is None:
                session.close()

    def fetch_history(self, symbol):
        if symbol not in {code for code, _, _ in ALL_DISPLAY_INDEXES}:
            raise ValueError("unsupported index symbol")
        session = self.session or requests.Session()
        try:
            errors = []
            # Multi-year cycle replay needs warm-up before the bull-market
            # start. Sina supports 1200 bars; Tencent only supports 640.
            if self.count > 640:
                try:
                    return self._sina_history(symbol)
                except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
                    errors.append(f"sina long history: {exc}")
            # The web host can return a Tencent WAF 501 page while the
            # alternate HTTPS host still serves the same daily API.
            for host in ("ifzq.gtimg.cn", "web.ifzq.gtimg.cn"):
                try:
                    response = session.get(
                        f"https://{host}/appstock/app/fqkline/get",
                        params={"param": f"{symbol},day,,,{min(self.count, 640)},qfq"},
                        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"},
                        timeout=self.timeout,
                    )
                    response.raise_for_status()
                    payload = response.json()
                    if payload.get("code", 0) != 0:
                        raise ValueError(f"Tencent API error: {payload.get('code')} {payload.get('msg', '')}")
                    # Exact symbol only; never substitute another asset.
                    stock = payload.get("data", {}).get(symbol, {})
                    raw_rows = stock.get("day") or []
                    rows = []
                    for item in raw_rows:
                        if not isinstance(item, list) or len(item) < 5:
                            raise ValueError("malformed index bar")
                        rows.append(dict(zip(("date", "open", "close", "high", "low"), item[:5])))
                        rows[-1]["volume"] = number(item[5]) if len(item) > 5 else None
                    if not rows:
                        raise ValueError(f"no daily bars for {symbol}")
                    normalize_bars(rows)  # Reject invalid data before accepting a host.
                    return rows, "tencent_index_daily"
                except (requests.RequestException, ValueError, TypeError, AttributeError) as exc:
                    errors.append(f"{host}: {exc}")
            try:
                return self._eastmoney_history(symbol)
            except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
                errors.append(f"eastmoney: {exc}")
            try:
                return self._sina_history(symbol)
            except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError) as exc:
                errors.append(f"sina: {exc}")
            raise RuntimeError(f"daily index fetch failed for {symbol}: " + "; ".join(errors))
        finally:
            if self.session is None:
                session.close()


class TencentIndexHourlyProvider:
    """Fetch explicit index 5-minute bars and aggregate them to 60-minute bars."""

    def __init__(self, count=640, timeout=6, session=None):
        self.count = max(240, min(640, int(count)))
        self.timeout = timeout
        self.session = session

    @staticmethod
    def _hourly(raw_rows, now=None):
        groups = {}
        local_now = now.replace(tzinfo=None) if now and now.tzinfo else now
        for item in raw_rows:
            if not isinstance(item, list) or len(item) < 6:
                continue
            try:
                stamp = datetime.strptime(str(item[0]), "%Y%m%d%H%M")
                values = {"open": float(item[1]), "close": float(item[2]),
                          "high": float(item[3]), "low": float(item[4]), "volume": float(item[5])}
            except (TypeError, ValueError):
                continue
            if local_now and stamp > local_now.replace(second=0, microsecond=0):
                continue
            if not (time(9, 30) <= stamp.time() <= time(11, 30) or time(13) <= stamp.time() <= time(15)):
                continue
            o, h, l, c = (values[key] for key in ("open", "high", "low", "close"))
            if not all(math.isfinite(v) and v > 0 for v in (o, h, l, c)) or not l <= min(o, c) <= max(o, c) <= h:
                continue
            # 09:30-09:59 is the first bucket; the lunch break naturally
            # leaves no bars between the 11:00 and 13:00 buckets.
            bucket = stamp.replace(minute=0, second=0, microsecond=0)
            key = bucket.isoformat()
            groups.setdefault(key, []).append((stamp, values))
        result = []
        for key, entries in sorted(groups.items()):
            entries.sort(key=lambda item: item[0])
            first, last = entries[0][1], entries[-1][1]
            result.append({
                "date": key, "open": first["open"], "close": last["close"],
                "high": max(item[1]["high"] for item in entries),
                "low": min(item[1]["low"] for item in entries),
                "volume": sum(item[1]["volume"] for item in entries),
                "sample_times": [stamp.isoformat() for stamp, _ in entries],
            })
        return result

    def fetch_history(self, symbol, now=None):
        if symbol not in {code for code, _, _ in ALL_DISPLAY_INDEXES}:
            raise ValueError("unsupported index symbol")
        session = self.session or requests.Session()
        try:
            response = session.get(
                "https://ifzq.gtimg.cn/appstock/app/kline/mkline",
                params={"param": f"{symbol},m5,,,{self.count}"},
                headers={"User-Agent": "Mozilla/5.0", "Referer": "https://gu.qq.com/"},
                timeout=self.timeout,
            )
            response.raise_for_status()
            stock = response.json().get("data", {}).get(symbol, {})
            rows = self._hourly(stock.get("m5") or [], now=now)
            if not rows:
                raise ValueError(f"no intraday bars for {symbol}")
            return rows, "tencent_index_60m"
        finally:
            if self.session is None:
                session.close()


class TencentIndexRegimeProvider:
    def __init__(self, kline=None, intraday_kline=None, ttl_seconds=600, schedule=None, config=None, weights=None,
                 now=None, initial_context=None):
        self.kline = kline or TencentIndexDailyProvider()
        self.intraday_kline = intraday_kline or TencentIndexHourlyProvider()
        self.ttl_seconds = max(0, int(ttl_seconds))
        self.schedule = schedule or AShareMarketSchedule()
        self.config = config or IndexRegimeConfig()
        self.weights = weights
        combine_index_regime({}, self.config, weights)  # Validate configuration early.
        self.now = now or (lambda: datetime.now(self.schedule.timezone))
        self._cache = initial_context
        self._checked = None
        self._morning_anchor_date = None
        self._lock = threading.Lock()

    def fetch(self):
        with self._lock:
            now = self.now()
            local_now = self.schedule.localize(now)
            expected = completed_session(now, self.schedule).isoformat()
            morning_anchor_due = (
                local_now.time() >= time(9, 40)
                and self._morning_anchor_date != local_now.date()
            )
            if (self._cache and self._checked is not None
                    and clock.monotonic() - self._checked < self.ttl_seconds
                    and self._cache.get("expected_date") == expected
                    and not morning_anchor_due):
                return deepcopy(self._cache)
            previous = (self._cache or {}).get("indexes", {})
            def fetch_one(spec):
                code, name, weight = spec
                row = {"code": code, "name": name, "weight": weight}
                old = previous.get(code) or {}
                closed_daily_bars = []
                try:
                    bars, source = self.kline.fetch_history(code)
                    volumes = {str(b.get("date")): number(b.get("volume")) for b in bars}
                    raw_bars = normalize_bars(bars)
                    bars = normalize_bars(raw_bars, completed_session(now, self.schedule))
                    closed_daily_bars = bars
                    if any(not self.schedule.is_trading_day(datetime.fromisoformat(b["date"]).date()) for b in bars):
                        raise ValueError("index bars contain nontrading dates; check holiday settings")
                    state = index_state(bars[-320:], self.config)
                    quality = "fresh" if state["date"] == expected and state["state"] != "unavailable" else "stale"
                    result = {**row, **state, "source": source, "quality": quality}
                    # Compact closed daily inputs for the separate long-term
                    # market-cycle panel. Never include today's unfinished bar.
                    result["phase_bars"] = [
                        {"date": b["date"], "open": b["open"], "high": b["high"],
                         "low": b["low"], "close": b["close"], "volume": volumes.get(b["date"])}
                        for b in bars
                    ]
                    # Keep today's unfinished daily bar separate from the
                    # confirmed history. The chart can show a daily
                    # estimate without mixing in the 60-minute KDJ series.
                    if raw_bars and raw_bars[-1]["date"] > expected:
                        provisional_history = calculate_index_history(raw_bars[-320:], self.config)
                        if provisional_history and provisional_history[-1]["date"] == raw_bars[-1]["date"]:
                            result["daily_provisional"] = {
                                **provisional_history[-1], "quality": "provisional",
                                "source": source, "timeframe": "日线预估",
                                "fetched_at": local_now.isoformat(),
                            }
                except Exception as exc:
                    result = {**old, **row, "quality": "cached" if old.get("date") else "unavailable",
                            "state": old.get("state", "unavailable"), "label": old.get("label", "数据不可用"),
                            "error": str(exc), "source": old.get("source", "unavailable")}
                try:
                    intraday_bars, intraday_source = self.intraday_kline.fetch_history(code, now=now)
                    intraday = intraday_index_state(intraday_bars, self.config)
                    result["intraday"] = {
                        **intraday, "source": intraday_source,
                        "quality": "provisional" if intraday["state"] != "unavailable" else "unavailable",
                        "timeframe": "60m", "completed_only": False,
                        "fetched_at": local_now.isoformat(),
                    }
                    # Tencent daily K-lines may still end at yesterday while
                    # the market is open. Upgrade the missing daily estimate
                    # from today's 60-minute OHLC aggregation.
                    existing_provisional = result.get("daily_provisional") or {}
                    if (result.get("quality") == "fresh" and
                            existing_provisional.get("date") != local_now.date().isoformat()):
                        provisional = daily_provisional_from_intraday(
                            closed_daily_bars,
                            intraday_bars, now, self.schedule, self.config,
                            source=f"{intraday_source}_daily_estimate",
                        )
                        if provisional is not None:
                            result["daily_provisional"] = provisional
                except Exception as intraday_exc:
                    # Keep the last intraday view visible, but label it cached
                    # so the UI cannot mistake it for a current signal.
                    old_intraday = old.get("intraday") or {}
                    result["intraday"] = {
                        **old_intraday,
                        "state": old_intraday.get("state", "unavailable"),
                        "label": old_intraday.get("label", "盘中小时线不可用"),
                        "quality": "cached" if old_intraday.get("date") else "unavailable",
                        "source": old_intraday.get("source", "unavailable"),
                        "timeframe": "60m", "completed_only": False,
                        "error": str(intraday_exc),
                    }
                return attach_technical(result, expected=expected)
            with ThreadPoolExecutor(max_workers=4) as pool:
                rows = list(pool.map(fetch_one, ALL_DISPLAY_INDEXES))
            result = combine_index_regime({row["code"]: row for row in rows}, self.config, self.weights)
            result["intraday_regime"] = combine_intraday_regime(
                {row["code"]: row.get("intraday", {}) for row in rows}, result["weights"]
            )
            result.update(observed_at=self.schedule.localize(now).isoformat(), expected_date=expected,
                          calendar="工作日＋MONITOR_TRADING_HOLIDAYS", completed_only=True,
                          intraday_timeframe="60m", intraday_provisional=True)
            for code, row in result["indexes"].items():
                # Auxiliary display indexes are not part of the composite
                # weighting model and therefore have no weight entry.
                row["weight"] = result["weights"].get(code, 0.0)
            self._cache, self._checked = result, clock.monotonic()
            if local_now.time() >= time(9, 40):
                self._morning_anchor_date = local_now.date()
            return deepcopy(result)
