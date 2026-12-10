"""Daily momentum and causal Wyckoff-style observations, independent of KDJ alerts."""
from __future__ import annotations

from copy import deepcopy
from datetime import date
import math
from statistics import mean

from features.index_regime import normalize_bars


VERSION = "daily-rsi-wyckoff-v1"
METHOD = [
    "RSI(14)使用Wilder平滑：首14次涨跌分别求平均，此后均值=(前均值×13+本次涨/跌幅)/14；RSI=100−100/(1+平均上涨/平均下跌)。平盘序列为50，只有上涨为100，只有下跌为0。",
    "上行趋势：收盘>MA20>MA60，且MA20和MA60均高于5个交易日前；下行反向，其余归为震荡/过渡。上行时RSI≥70或KDJ高位可持续钝化，不单独触发卖出；下行时超卖不等于底部。",
    "威克夫采用可解释的候选事件规则，不自动确认完整A—E吸筹/派发阶段。支撑/阻力取此前40根K线最低/最高，排除当日；区间宽度≤25%，上下沿各有至少2次相隔5日的触及才视为有效区间。",
    "Spring候选：有效区间下沿被跌破但收盘收回、收于当日振幅上部40%，同源量比≥1.2。UT候选：刺穿上沿后收回区间、收于振幅下部40%，量比≥1.2。都需后续测试。",
    "SOS/SOW候选：突破有效区间上/下沿至少0.5%，量比≥1.5，振幅≥此前20日均幅1.2倍，收盘靠近突破方向的40%区域。",
    "Spring测试/LPS候选：此前10日内有Spring/SOS，回测其固定支撑±2%，收盘守住、收阳且量比≤0.8；中间收盘曾失守支撑则作废。固定支撑失守仍使后续信号失效。",
    "量比=当日成交量/此前20日平均成交量，不包含当日；缺失、零量或无效量时不判定量价事件。高量≥1.8倍但振幅≤均幅0.8倍，只提示努力与结果背离，方向待确认。",
    "所有新图仅使用已收盘日线；盘中KDJ仍单独展示。历史事件当日即可计算，不使用未来K线、不追溯回填确认日期。不同数据源/复权口径可能产生差异。",
]
EVENT_LABELS = {"spring": "Spring · 假跌破候选", "ut": "UT · 假突破候选",
                "sos": "SOS · 强势突破候选", "sow": "SOW · 弱势跌破候选",
                "test": "Test · 缩量测试候选", "lps": "LPS · 回踩支撑候选"}


def finite(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def bars_with_volume(rows, through=None):
    """Keep vendor volume separate from the legacy OHLC-only normalizer."""
    volumes = {str(r.get("date")): finite(r.get("volume")) for r in rows}
    return [{**bar, "volume": volumes.get(bar["date"])} for bar in normalize_bars(rows, through)]


def _touches(rows, key, level, tolerance):
    last, count = -5, 0
    for i, row in enumerate(rows):
        if abs(row[key] / level - 1) <= tolerance and i - last >= 5:
            last, count = i, count + 1
    return count


def _event(point, previous, history):
    """All boundaries and volume baselines precede the evaluated session."""
    point.update(support=None, resistance=None, range_valid=False, volume_ratio=None,
                 spread_ratio=None, event=None, event_label="无明确量价事件", evidence=[], invalidation=None,
                 wyckoff_quality="unavailable", effort=None)
    if len(previous) < 40 or not point["ohlc_valid"] or not all(r["ohlc_valid"] for r in previous[-40:]):
        point["event_label"] = "价格区间历史不足"
        return
    window = previous[-40:]
    support, resistance = min(r["low"] for r in window), max(r["high"] for r in window)
    range_valid = (0 < resistance / support - 1 <= .25 and
                   _touches(window, "low", support, .015) >= 2 and
                   _touches(window, "high", resistance, .015) >= 2)
    point.update(support=support, resistance=resistance, range_valid=range_valid)
    volumes = [r["volume"] for r in previous[-20:]]
    if not point["volume"] or point["volume"] <= 0 or not all(v is not None and v > 0 for v in volumes):
        point["event_label"] = "成交量不足，暂停量价判断"
        return
    vr = point["volume"] / mean(volumes)
    span = point["high"] - point["low"]
    avg_span = mean(r["high"] - r["low"] for r in previous[-20:])
    spread_ratio = span / avg_span if avg_span > 0 else None
    position = (point["close"] - point["low"]) / span if span else .5
    point.update(volume_ratio=vr, spread_ratio=spread_ratio, wyckoff_quality="available")
    if not range_valid:
        point["event_label"] = "尚未形成有效震荡区间"
    if vr >= 1.8 and spread_ratio is not None and spread_ratio <= .8:
        point["effort"] = "放量但价格推进有限，供需分歧待确认"
    event = None
    if range_valid:
        if point["low"] < support and point["close"] > support and position >= .6 and vr >= 1.2:
            event = "spring"
        elif point["high"] > resistance and point["close"] < resistance and position <= .4 and vr >= 1.2:
            event = "ut"
        elif spread_ratio is not None and spread_ratio >= 1.2 and vr >= 1.5:
            if point["close"] > resistance * 1.005 and position >= .6:
                event = "sos"
            elif point["close"] < support * .995 and position <= .4:
                event = "sow"
    if event:
        point.update(event=event, event_label=EVENT_LABELS[event],
                     evidence=[f"此前40日有效区间 {support:.3f}—{resistance:.3f}",
                               f"量比 {vr:.2f}；收盘位于当日振幅 {position*100:.1f}% 处"],
                     invalidation=point["low"] if event == "spring" else resistance if event == "sos"
                                  else point["high"] if event == "ut" else support)
        return
    for distance, prior in enumerate(reversed(history[-10:]), 1):
        if prior.get("event") not in {"spring", "sos"}:
            continue
        level = prior["support"] if prior["event"] == "spring" else prior["resistance"]
        intervening = history[len(history) - distance + 1:]
        if any(r["close"] < level for r in intervening):
            continue
        if (level * .98 <= point["low"] <= level * 1.02 and point["close"] >= level and
                point["close"] > point["open"] and vr <= .8):
            event = "test" if prior["event"] == "spring" else "lps"
            point.update(event=event, event_label=EVENT_LABELS[event], anchor_date=prior["date"],
                         invalidation=level, evidence=[f"回测 {prior['date']} 事件的固定支撑 {level:.3f}",
                                                       f"量比 {vr:.2f}，缩量收阳且守住支撑"])
            return


def technical_history(raw, through=None):
    by_date = {}
    for row in raw:
        day = date.fromisoformat(str(row["date"]))
        if through and day > date.fromisoformat(str(through)):
            continue
        close = finite(row.get("close"))
        if close is None or close <= 0:
            raise ValueError("invalid daily close")
        values = {key: finite(row.get(key)) for key in ("open", "high", "low")}
        ohlc_valid = (all(v is not None and v > 0 for v in values.values()) and
                      values["low"] <= min(values["open"], close) <= max(values["open"], close) <= values["high"])
        point = {"date": day.isoformat(), "close": close, **values, "ohlc_valid": ohlc_valid,
                 "volume": finite(row.get("volume"))}
        if day in by_date and by_date[day] != point:
            raise ValueError("conflicting daily technical bars")
        by_date[day] = point
    bars = [by_date[d] for d in sorted(by_date)]
    closes = [r["close"] for r in bars]
    result, gains, losses = [], [], []
    gain = loss = None
    for i, bar in enumerate(bars):
        if i:
            delta = closes[i] - closes[i - 1]
            gains.append(max(delta, 0))
            losses.append(max(-delta, 0))
            if i == 14:
                gain, loss = mean(gains), mean(losses)
            elif i > 14:
                gain, loss = (gain * 13 + gains[-1]) / 14, (loss * 13 + losses[-1]) / 14
        rsi = None if gain is None else 50.0 if gain == loss == 0 else 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)
        ma20 = mean(closes[i - 19:i + 1]) if i >= 19 else None
        ma60 = mean(closes[i - 59:i + 1]) if i >= 59 else None
        trend, trend_label = "unavailable", "趋势历史不足"
        if i >= 64:
            old20, old60 = mean(closes[i - 24:i - 4]), mean(closes[i - 64:i - 4])
            if closes[i] > ma20 > ma60 and ma20 > old20 and ma60 > old60:
                trend, trend_label = "up", "上行趋势"
            elif closes[i] < ma20 < ma60 and ma20 < old20 and ma60 < old60:
                trend, trend_label = "down", "下行趋势"
            else:
                trend, trend_label = "range", "震荡／趋势过渡"
        point = {**bar, "rsi14": rsi, "ma20": ma20, "ma60": ma60, "trend": trend, "trend_label": trend_label}
        _event(point, bars[max(0, i - 40):i], result)
        result.append(point)
    return result


def technical_summary(latest, kdj, quality):
    if not latest:
        return "日线历史不足，等待行情更新", []
    rsi, trend, event = latest.get("rsi14"), latest["trend"], latest.get("event")
    if quality != "fresh":
        return "数据为缓存或日期滞后，暂停当前多指标判断", ["图表保留历史值；请先核对截止日期和数据源。"]
    notes = []
    if trend == "up":
        headline = "趋势偏强，观察回踩支撑"
        notes.append("上涨趋势中KDJ/RSI可能持续高位，超买不单独作为卖出依据。")
        if rsi is not None and rsi >= 70:
            notes.append("RSI处于强势高位，避免追涨；留意MA20及突破后的支撑。")
    elif trend == "down":
        headline = "下行趋势，先等待止跌结构"
        notes.append("超卖或KDJ金叉可能只是反弹，不直接认定买点。")
    elif trend == "range":
        headline = "震荡／过渡，结合区间与动量观察"
        notes.append("区间边界、RSI恢复与KDJ交叉需互相验证。")
    else:
        headline = "长期趋势样本不足，暂不综合判断"
    if rsi is not None:
        notes.append(f"RSI14 {rsi:.2f}：" + ("动量偏强" if rsi > 50 else "动量偏弱" if rsi < 50 else "中性"))
    if kdj and all(finite(kdj.get(key)) is not None for key in ("k", "d")):
        notes.append("日线KDJ：" + ("当日金叉" if kdj.get("golden_cross") else "当日死叉" if kdj.get("death_cross") else
                     "K在D上方" if (kdj.get("k") or 0) > (kdj.get("d") or 0) else "K未在D上方"))
    if event:
        notes.append(latest["event_label"] + "，需要后续价格确认。")
        if event in {"ut", "sow"}:
            headline = "量价转弱警示，观察支撑与突破失败风险"
        elif trend == "down":
            notes.append("量价修复与下行趋势仍冲突，等待趋势改善。")
    elif latest.get("wyckoff_quality") != "available":
        notes.append(latest["event_label"] + "；不推断吸筹或派发。")
    else:
        notes.append(latest["event_label"] + "；不能仅凭横盘判断吸筹。")
    if latest.get("effort"):
        notes.append(latest["effort"])
    return headline, notes


def attach_technical(row, raw=None, expected=None):
    """Attach daily-only output; downgrade both cached and outdated persisted signals."""
    if raw is not None:
        try:
            history = technical_history(raw, expected)
        except (ValueError, TypeError, KeyError, OverflowError):
            # A bad supplemental series must not take down KDJ or the page.
            row["technical"] = {
                "version": VERSION, "history": [], "latest": {}, "quality": "unavailable",
                "headline": "日线数据校验失败，暂停多指标判断", "notes": [], "method": METHOD,
                "timeframe": "日线收盘", "source": row.get("source", "unavailable"), "partial": True,
            }
            return row
        technical = {"version": VERSION, "history": history[-360:], "latest": history[-1] if history else {}}
    else:
        technical = deepcopy(row.get("technical") or {})
        if not technical:
            return attach_technical(row, row.get("phase_bars") or row.get("history") or [], expected)
    latest = technical.get("latest") or {}
    quality = row.get("quality", "unavailable")
    if expected and latest.get("date") != str(expected) and quality == "fresh":
        quality = "stale"
    if not latest:
        quality = "unavailable"
    # Avoid mixing a stale KDJ row into a newer technical summary.
    kdj = row if row.get("date") == latest.get("date") else {}
    headline, notes = technical_summary(latest, kdj, quality)
    technical.update(quality=quality, date=latest.get("date"), source=row.get("source", "unavailable"),
                     timeframe="日线收盘", headline=headline, notes=notes, method=METHOD,
                     partial=latest.get("wyckoff_quality") != "available")
    row["technical"] = technical
    return row
