"""Causal daily index regions, independent of individual stock scores."""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import date, datetime


INDEXES = (
    ("sh000001", "上证指数", 0.30),
    ("sh000300", "沪深300", 0.25),
    ("sz399006", "创业板指", 0.25),
    ("sh000688", "科创50", 0.20),
)
VERSION = "index-kdj-9-3-3-v1"


@dataclass(frozen=True)
class IndexRegimeConfig:
    period: int = 9
    minimum_bars: int = 60
    lower: float = 20
    upper: float = 80
    watch_days: int = 2
    recent_days: int = 5
    bottom_area_threshold: float = 60
    confirm_threshold: float = 50

    def __post_init__(self):
        if self.period < 2 or self.minimum_bars < max(60, self.period):
            raise ValueError("index history requires 60 bars and a full RSV window")
        if not 0 < self.lower < self.upper < 100 or min(self.watch_days, self.recent_days) < 1:
            raise ValueError("invalid index region parameters")
        if not 0 <= self.bottom_area_threshold <= 100 or not 0 < self.confirm_threshold <= 100:
            raise ValueError("invalid index aggregate thresholds")


def normalize_bars(rows: list[dict], through: date | None = None) -> list[dict]:
    by_date = {}
    for row in rows:
        day = date.fromisoformat(str(row["date"]))
        if through is not None and day > through:
            continue
        values = {key: float(row[key]) for key in ("open", "high", "low", "close")}
        if not all(math.isfinite(v) and v > 0 for v in values.values()):
            raise ValueError("invalid index OHLC values")
        if not values["low"] <= min(values["open"], values["close"]) <= max(values["open"], values["close"]) <= values["high"]:
            raise ValueError("invalid index OHLC range")
        bar = {"date": day.isoformat(), **values}
        if day in by_date and by_date[day] != bar:
            raise ValueError("conflicting index bars")
        by_date[day] = bar
    return [by_date[day] for day in sorted(by_date)]


def calculate_index_history(rows: list[dict], config: IndexRegimeConfig | None = None) -> list[dict]:
    config = config or IndexRegimeConfig()
    bars = normalize_bars(rows)
    k = d = rsv = 50.0
    lower_days = upper_days = 0
    last_golden = last_death = None
    history = []
    closes = [row["close"] for row in bars]
    for i in range(config.period - 1, len(bars)):
        bar = bars[i]
        window = bars[i - config.period + 1:i + 1]
        low, high = min(r["low"] for r in window), max(r["high"] for r in window)
        if high > low:
            rsv = (bar["close"] - low) / (high - low) * 100
        pk, pd = k, d
        k = (2 * k + rsv) / 3
        d = (2 * d + k) / 3
        golden = bool(history) and pk <= pd and k > d
        death = bool(history) and pk >= pd and k < d
        if golden:
            last_golden = bar["date"]
        if death:
            last_death = bar["date"]
        oversold, overbought = max(k, d) < config.lower, min(k, d) > config.upper
        lower_days = lower_days + 1 if oversold else 0
        upper_days = upper_days + 1 if overbought else 0
        recent = history[-(config.recent_days - 1):] if config.recent_days > 1 else []
        recent_low = oversold or any(r["oversold"] for r in recent)
        recent_high = overbought or any(r["overbought"] for r in recent)
        ma20 = sum(closes[i - 19:i + 1]) / 20 if i >= 19 else None
        ma60 = sum(closes[i - 59:i + 1]) / 60 if i >= 59 else None
        below = ma60 is not None and bar["close"] < ma20 < ma60
        above = ma60 is not None and bar["close"] > ma20 > ma60
        ready = i + 1 >= config.minimum_bars
        if not ready:
            state, label = "unavailable", "历史数据不足"
        elif recent_low and golden:
            state, label = "bottom_confirming", "底部确认中"
        elif recent_high and death:
            state, label = "top_confirming", "顶部确认中"
        elif lower_days >= config.watch_days:
            state, label = ("oversold_downtrend", "超跌但仍在下行趋势") if below else ("oversold_watch", "超跌观察区")
        elif upper_days >= config.watch_days:
            state, label = "overbought_watch", "超买观察区"
        elif oversold:
            state, label = "oversold_entering", "进入超跌区，待持续确认"
        elif overbought:
            state, label = "overbought_entering", "进入超买区，待持续确认"
        else:
            state, label = "neutral", "中性"
        history.append({
            "date": bar["date"], "close": bar["close"], "rsv": rsv, "k": k, "d": d, "j": 3 * k - 2 * d,
            "ma20": ma20, "ma60": ma60, "llv": low, "hhv": high, "previous_k": pk, "previous_d": pd,
            "previous_close": bars[i - 1]["close"] if i > 0 else None,
            "state": state, "label": label, "oversold": oversold, "overbought": overbought,
            "oversold_days": lower_days, "overbought_days": upper_days,
            "recent_oversold": recent_low, "recent_overbought": recent_high,
            "golden_cross": golden, "death_cross": death,
            "last_golden_cross": last_golden, "last_death_cross": last_death,
            "bottom_confirmed": ready and recent_low and golden, "top_confirmed": ready and recent_high and death,
            "oversold_strength": max(0.0, (config.lower - max(k, d)) / config.lower * 100),
            "overbought_strength": max(0.0, (min(k, d) - config.upper) / (100 - config.upper) * 100),
            "below_trend": below, "above_trend": above, "sample_days": i + 1,
        })
    return history


def index_state(rows: list[dict], config: IndexRegimeConfig | None = None) -> dict:
    history = calculate_index_history(rows, config)
    if not history:
        return {"state": "unavailable", "label": "历史数据不足", "date": None, "history": []}
    return {**history[-1], "history": history}


def calculate_intraday_index_history(rows: list[dict], config: IndexRegimeConfig | None = None) -> list[dict]:
    """Calculate the same KDJ region rules on completed/partial 60-minute bars.

    Intraday labels retain their timestamp and are deliberately kept separate
    from daily history so a provisional bar can never overwrite a daily close.
    """
    base = config or IndexRegimeConfig()
    minimum_bars = min(base.minimum_bars, 20)
    bars = []
    for row in rows:
        stamp = str(row.get("date") or row.get("time") or "")
        try:
            parsed = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
        except ValueError:
            try:
                parsed = datetime.strptime(stamp, "%Y%m%d%H%M")
            except ValueError:
                continue
        values = {key: float(row[key]) for key in ("open", "high", "low", "close")}
        if not all(math.isfinite(value) and value > 0 for value in values.values()):
            continue
        if not values["low"] <= min(values["open"], values["close"]) <= max(values["open"], values["close"]) <= values["high"]:
            continue
        bars.append({"date": parsed.isoformat(), **values})
    bars.sort(key=lambda row: row["date"])
    k = d = rsv = 50.0
    history = []
    for i in range(base.period - 1, len(bars)):
        bar = bars[i]
        window = bars[i - base.period + 1:i + 1]
        low, high = min(row["low"] for row in window), max(row["high"] for row in window)
        if high > low:
            rsv = (bar["close"] - low) / (high - low) * 100
        previous_k, previous_d = k, d
        k, d = (2 * k + rsv) / 3, (2 * d + (2 * k + rsv) / 3) / 3
        golden = bool(history) and previous_k <= previous_d and k > d
        death = bool(history) and previous_k >= previous_d and k < d
        oversold = max(k, d) < base.lower
        overbought = min(k, d) > base.upper
        recent = history[-(base.recent_days - 1):] if base.recent_days > 1 else []
        recent_low = oversold or any(row["oversold"] for row in recent)
        recent_high = overbought or any(row["overbought"] for row in recent)
        ready = i + 1 >= minimum_bars
        if not ready:
            state, label = "unavailable", "小时线数据不足"
        elif recent_low and golden:
            state, label = "bottom_confirming", "盘中低位确认中"
        elif recent_high and death:
            state, label = "top_confirming", "盘中高位确认中"
        elif oversold:
            state, label = "oversold_watch", "盘中超跌观察区"
        elif overbought:
            state, label = "overbought_watch", "盘中超买观察区"
        else:
            state, label = "neutral", "盘中中性"
        history.append({
            "date": bar["date"], "close": bar["close"], "rsv": rsv, "k": k, "d": d, "j": 3 * k - 2 * d,
            "previous_k": previous_k, "previous_d": previous_d,
            "state": state, "label": label, "oversold": oversold, "overbought": overbought,
            "golden_cross": golden, "death_cross": death,
            "bottom_confirmed": ready and recent_low and golden,
            "top_confirmed": ready and recent_high and death,
            "sample_days": i + 1,
        })
    if not history:
        return []
    return history


def intraday_index_state(rows: list[dict], config: IndexRegimeConfig | None = None) -> dict:
    history = calculate_intraday_index_history(rows, config)
    if not history:
        return {"state": "unavailable", "label": "小时线数据不足", "date": None, "history": []}
    return {**history[-1], "history": history}


def combine_index_regime(indexes: dict[str, dict], config: IndexRegimeConfig | None = None,
                         weights: dict[str, float] | None = None) -> dict:
    config = config or IndexRegimeConfig()
    weights = weights if weights is not None else {code: weight for code, _, weight in INDEXES}
    if set(weights) != {code for code, _, _ in INDEXES} or not all(math.isfinite(v) and v > 0 for v in weights.values()):
        raise ValueError("four positive index weights required")
    total = sum(weights.values())
    weights = {code: value / total for code, value in weights.items()}
    available = {code: row for code, row in indexes.items()
                 if code in weights and row.get("state") != "unavailable" and row.get("quality") == "fresh"}
    complete = len(available) == len(INDEXES) and len({r.get("date") for r in available.values()}) == 1
    low_count = sum(r.get("oversold_days", 0) >= config.watch_days for r in available.values())
    high_count = sum(r.get("overbought_days", 0) >= config.watch_days for r in available.values())
    def weighted(key):
        return sum(weights[code] * float(row.get(key) or 0) for code, row in available.items())
    bottom_area, top_area = weighted("oversold_strength"), weighted("overbought_strength")
    bottom_confirm, top_confirm = weighted("bottom_confirmed") * 100, weighted("top_confirmed") * 100
    if not complete:
        state, label = "unavailable", "指数数据不完整或过期，暂不综合判断"
    elif any(r["oversold"] for r in available.values()) and any(r["overbought"] for r in available.values()):
        state, label = "divergent", "指数分化"
    elif bottom_confirm >= config.confirm_threshold and sum(r["recent_oversold"] for r in available.values()) >= 2:
        state, label = "bottom_confirming", "指数底部确认中"
    elif top_confirm >= config.confirm_threshold and sum(r["recent_overbought"] for r in available.values()) >= 2:
        state, label = "top_confirming", "指数顶部确认中"
    elif low_count >= 2 and bottom_area >= config.bottom_area_threshold:
        state, label = "bottom_watch", "指数超跌观察区"
    elif high_count >= 2:
        state, label = "top_watch", "指数超买观察区"
    elif any(r["oversold"] for r in available.values()):
        state, label = "partial_oversold", "部分指数超跌，未达综合观察门槛"
    elif any(r["overbought"] for r in available.values()):
        state, label = "partial_overbought", "部分指数超买，未达综合观察门槛"
    else:
        state, label = "neutral", "指数环境中性"
    advice = {
        "bottom_watch": "超跌不等于见底，观察止跌与金叉；不降低个股推送门槛。",
        "bottom_confirming": "出现低位金叉共振，关注个股承接与风险约束；不视为已见底。",
        "top_watch": "高位可能持续，关注追高风险及趋势变化。",
        "top_confirming": "出现高位死叉共振，优先核查个股风险。",
        "divergent": "指数方向分化，分别观察对应板块。",
        "unavailable": "数据不足、过期或日期不一致，保留单指数信息，不推断综合状态。",
    }.get(state, "按个股技术、资金及风险条件观察。")
    return {
        "version": VERSION, "state": state, "label": label, "advice": advice,
        "quality": "fresh" if complete else "unavailable", "available_count": len(available),
        "bottom_area_score": round(bottom_area, 2) if complete else None,
        "top_area_score": round(top_area, 2) if complete else None,
        "bottom_confirm_score": round(bottom_confirm, 2) if complete else None,
        "top_confirm_score": round(top_confirm, 2) if complete else None,
        "bottom_index_count": low_count, "top_index_count": high_count,
        "as_of": next(iter(available.values()))["date"] if complete else None,
        "weights": weights, "indexes": indexes, "parameters": asdict(config),
        "method": "RSV=(收盘-近9日最低)/(近9日最高-近9日最低)×100；K=(2×昨日K+RSV)/3；D=(2×昨日D+K)/3；J=3K-2D。初始K/D/RSV=50；零振幅沿用上一RSV；不足60根不判断。",
    }


def combine_intraday_regime(indexes: dict[str, dict], weights: dict[str, float] | None = None) -> dict:
    """Combine provisional 60-minute states without changing daily decisions."""
    weights = weights or {code: weight for code, _, weight in INDEXES}
    total = sum(float(weights.get(code, 0)) for code, _, _ in INDEXES)
    normalized = {code: float(weights.get(code, 0)) / total for code, _, _ in INDEXES} if total > 0 else {}
    available = {code: indexes[code] for code, _, _ in INDEXES
                 if code in indexes and indexes[code].get("quality") == "provisional"
                 and indexes[code].get("state") != "unavailable"}
    dates = {row.get("date") for row in available.values()}
    complete = len(available) == len(INDEXES) and len(dates) == 1
    if not complete:
        state, label = "unavailable", "盘中指数数据不完整"
    elif any(row.get("oversold") for row in available.values()) and any(row.get("overbought") for row in available.values()):
        state, label = "divergent", "盘中指数分化"
    elif sum(normalized[code] for code, row in available.items() if row.get("bottom_confirmed")) >= .5:
        state, label = "bottom_confirming", "盘中低位确认中"
    elif sum(normalized[code] for code, row in available.items() if row.get("top_confirmed")) >= .5:
        state, label = "top_confirming", "盘中高位确认中"
    elif sum(normalized[code] for code, row in available.items() if row.get("oversold")) >= .5:
        state, label = "bottom_watch", "盘中超跌观察区"
    elif sum(normalized[code] for code, row in available.items() if row.get("overbought")) >= .5:
        state, label = "top_watch", "盘中超买观察区"
    else:
        state, label = "neutral", "盘中指数环境中性"
    return {
        "state": state, "label": label,
        "quality": "provisional" if complete else "unavailable",
        "as_of": next(iter(dates)) if complete else None,
        "weights": normalized, "timeframe": "60m",
        "advice": "盘中预判仅供观察，收盘后以日线确认结果为准。",
    }


def compact_context(context: dict) -> dict:
    """Store current evidence in stock snapshots, chart series in the index table."""
    indexes = {}
    for code, row in context.get("indexes", {}).items():
        compact = {k: v for k, v in row.items() if k not in {"history", "phase_bars"}}
        if isinstance(compact.get("technical"), dict):
            compact["technical"] = {k: v for k, v in compact["technical"].items()
                                    if k not in {"history", "method"}}
        if isinstance(compact.get("intraday"), dict):
            compact["intraday"] = {k: v for k, v in compact["intraday"].items() if k != "history"}
        indexes[code] = compact
    return {**context, "indexes": indexes}
