"""Read-only TRIN interpretation; no trading or notification side effects."""
from copy import deepcopy
from statistics import mean

from features.market_phase import number


REFERENCES = {
    "shanghai": ("sh000001", "上证指数"),
    "shenzhen": ("sz399001", "深证成指"),
    "chinext": ("sz399006", "创业板指"),
    "star": ("sh000688", "科创50"),
}


def add_trin_guidance(breadth, context, expected):
    result = deepcopy(breadth)
    trin = result.get("trin") or {}
    day = trin.get("date")
    current = (day == result.get("date") == str(expected)
               and result.get("quality") == "fresh" and trin.get("quality") == "fresh")
    for key, group in trin.get("groups", {}).items():
        value = number(group.get("trin"))
        up, down = number(group.get("advances")), number(group.get("declines"))
        valid = value is not None and value > 0 and up is not None and down is not None and up > 0 and down > 0
        if not valid:
            interpretation = "涨跌样本不足，暂不能判断"
        elif up < down and value < 1:
            interpretation = "跌多涨少，上涨侧平均成交额较大；不能据此抄底"
        elif up > down and value < 1:
            interpretation = "涨多跌少，上涨侧平均成交额较大；结合价格确认"
        elif up < down and value > 1:
            interpretation = "跌多涨少，下跌侧平均成交额较大；继续等待止跌"
        elif up > down and value > 1:
            interpretation = "涨多跌少，但下跌侧平均成交额较大；留意分化"
        else:
            interpretation = "家数或平均成交额相对均衡，方向待确认"
        group["state"] = interpretation
        checks = [
            {"label": "成交额版 TRIN < 1", "met": value < 1 if valid and current else None},
            {"label": "上涨家数 > 下跌家数", "met": up > down if valid and current else None},
        ]
        notes = []
        reference = REFERENCES.get(key)
        if reference:
            code, name = reference
            row = context.get("indexes", {}).get(code, {})
            raw = row.get("phase_bars") or row.get("history") or []
            bars = sorted({b.get("date"): b for b in raw
                           if b.get("date") and b["date"] <= str(expected)}.values(), key=lambda b: b["date"])
            last = bars[-6:]
            closes = [number(b.get("close")) for b in last]
            ready = (current and row.get("quality") == "fresh" and row.get("date") == day
                     and len(last) == 6 and last[-1]["date"] == day
                     and all(c is not None and c > 0 for c in closes))
            ma5 = mean(closes[-5:]) if ready else None
            previous_ma5 = mean(closes[:5]) if ready else None
            above = closes[-1] > ma5 if ready else None
            reclaimed = above and closes[-2] <= previous_ma5 if ready else None
            checks.append({"label": f"{name}收盘站上 MA5", "met": above})
            group["price_reference"] = {"name": name, "date": last[-1]["date"] if last else None,
                                        "close": closes[-1] if ready else None, "ma5": ma5,
                                        "reclaimed_today": reclaimed}
            notes.append("价格参照为对应指数，成分范围与市场代码样本并不完全相同。")
            if ready:
                notes.append("今日由 MA5 下方收复。" if reclaimed else "已在 MA5 上方，非今日首次收复。" if above else "尚未站上 MA5，等待价格确认。")
                tech = row.get("technical") or {}
                latest = tech.get("latest") or {}
                if tech.get("quality") == "fresh" and latest.get("date") == day:
                    rsi = number(latest.get("rsi14"))
                    if rsi is not None:
                        notes.append(f"RSI14 {rsi:.2f}；" + ("仍在30以下，动量恢复待观察。" if rsi < 30 else "已在30以上，不等于确认底部。"))
                    if latest.get("trend") == "down":
                        notes.append("中期趋势仍向下，短线条件成立也不代表趋势反转。")
        else:
            notes.append("总市场没有唯一对应指数；只汇总家数与成交额，MA5确认请看各宽基卡片。")
        if not current or not valid:
            status = "待收盘核对或数据不足，暂停联合判断"
        elif not reference:
            status = "总市场量价条件满足，继续核对各指数价格" if all(c["met"] for c in checks) else "总市场量价条件未齐，继续观察"
        elif any(c["met"] is None for c in checks):
            status = "价格数据不足或日期不一致，暂停联合判断"
        elif all(c["met"] for c in checks):
            status = "联合观察条件满足，等待回踩确认（非买入信号）"
        else:
            status = "联合观察条件未齐，继续等待"
        group["guidance"] = {"status": status, "checks": checks, "notes": notes,
                             "historical_only": not current}
    return result
