"""Causal, explainable market-cycle observations; never an order signal."""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from statistics import mean, median
import math


PHASES = {
    "bear": "熊市下跌",
    "base": "熊市末期／筑底观察",
    "repair": "趋势修复／牛市初期观察",
    "bull": "趋势扩张／牛市中期观察",
    "divergence": "高位分化／牛市后期观察",
    "weakening": "趋势转弱／熊市初期观察",
    "range": "震荡／方向未明",
    "unavailable": "数据不足，暂不判断阶段",
}
INDEX_CODES = ("sh000001", "sh000300", "sz399001", "sz399006", "sh000688")
CONFIRM_DAYS = 3
SCORE_RULES = (
    ("above_ma60", "收盘 > MA60", 20),
    ("ma60_rising", "MA60 较20个交易日前上升", 15),
    ("above_ma120", "收盘 > MA120", 15),
    ("ma120_rising", "MA120 较20个交易日前上升", 15),
    ("above_ma250", "收盘 > MA250", 15),
    ("ma250_rising", "MA250 较20个交易日前上升", 10),
    ("weekly_bull", "已完成周收盘 > 周MA20，且周MA20较4周前上升", 10),
)
PHASE_RULES = [
    "趋势转弱：趋势分低于45，且此前20个交易日内趋势分曾达到75。",
    "趋势扩张：趋势分至少75，且已完成周线走强（综合判断要求至少3/5指数周线走强）。",
    "趋势修复：趋势分至少45、收盘高于MA60、20日涨幅为正（综合要求至少3/5指数在MA60上方）。",
    "筑底观察：趋势分不超过40、20日涨幅非负、5日涨幅为正；只表示反弹改善，不确认底部。",
    "熊市下跌：趋势分不超过25、收盘低于MA60（综合要求至少3/5指数在MA60下方）。",
    "其他情况归为震荡；综合指标按五指数等权计算，与原KDJ环境权重独立。",
    "高位分化：综合趋势分至少65、均值60日回撤不超过10%，且板块MA60参与率低于45%、较20日前下降至少15个百分点。",
    "按以上顺序匹配基础阶段，再检查高位分化；候选阶段连续3个交易日成立才切换。",
]
EXCLUDED_SECTORS = {"大盘蓝筹", "大盘宽基", "中盘宽基", "小盘宽基", "红利", "创业板", "科创板", "农产品"}


def number(value):
    try:
        value = float(value)
        return value if math.isfinite(value) else None
    except (TypeError, ValueError):
        return None


def change(current, previous):
    return (current / previous - 1) * 100 if previous else None


def _trin_group(rows, label, scope):
    """Calculate Arms/TRIN from the same-day cross section.

    ``amount`` is used as volume because Tencent exposes it consistently as
    turnover value.  Zero-price/zero-turnover rows are excluded so suspended
    securities cannot make the denominator look artificially strong.
    """
    advances = [r for r in rows if r["pct_change"] > 0]
    declines = [r for r in rows if r["pct_change"] < 0]
    unchanged = len(rows) - len(advances) - len(declines)
    up_amount = sum(r["amount"] for r in advances)
    down_amount = sum(r["amount"] for r in declines)
    count_ratio = len(advances) / len(declines) if declines else None
    amount_ratio = up_amount / down_amount if down_amount else None
    trin = count_ratio / amount_ratio if count_ratio is not None and amount_ratio else None
    if trin is None:
        state = "不可计算（上涨或下跌成交额为0）"
    elif trin < 0.8:
        state = "量能偏向上涨"
    elif trin > 1.2:
        state = "量能偏向下跌"
    else:
        state = "量价基本平衡"
    return {
        "label": label, "scope": scope, "samples": len(rows),
        "advances": len(advances), "declines": len(declines), "unchanged": unchanged,
        "up_amount": up_amount, "down_amount": down_amount,
        "trin": trin, "state": state,
    }


def trin_stats(quotes, date_value=None):
    """Return total and board-level TRIN from valid A-share quote rows.

    These are broad-market *sample* buckets because the quote scan does not
    carry the official, periodically rebalanced CSI constituent files. The
    response says so explicitly instead of presenting code-prefix buckets as
    an official CSI 300/50 constituent calculation.
    """
    unique = {}
    excluded = {"beijing": 0, "suspended": 0, "invalid": 0, "stale": 0}
    for quote in quotes:
        if date_value and str(getattr(quote, "timestamp", ""))[:10] != str(date_value):
            continue
        code = str(getattr(quote, "code", "")).zfill(6)
        if code.startswith(("4", "8")):
            excluded["beijing"] += 1
            continue
        if getattr(quote, "stale", False):
            excluded["stale"] += 1
            continue
        metadata = getattr(quote, "metadata", {}) or {}
        if metadata.get("suspended") or metadata.get("is_suspended"):
            excluded["suspended"] += 1
            continue
        try:
            price, amount, pct = float(quote.price), float(quote.amount), float(quote.pct_change)
        except (TypeError, ValueError):
            excluded["invalid"] += 1
            continue
        if not all(math.isfinite(v) for v in (price, amount, pct)) or price <= 0 or amount <= 0:
            excluded["suspended" if price <= 0 or amount <= 0 else "invalid"] += 1
            continue
        unique[code] = {"code": code, "price": price, "amount": amount, "pct_change": pct}
    rows = list(unique.values())
    groups = [
        ("total", "沪深A股总样本", "剔除北交所、停牌/无成交、过期和重复代码"),
        ("shanghai", "上证市场宽基样本", "60/68开头，按市场代码代理"),
        ("shenzhen", "深证市场宽基样本", "00/30开头，按市场代码代理"),
        ("chinext", "创业板宽基样本", "30开头，按市场代码代理"),
        ("star", "科创板宽基样本", "68开头，按市场代码代理"),
    ]
    result = {}
    for key, label, scope in groups:
        if key == "total":
            selected = rows
        elif key == "shanghai":
            selected = [r for r in rows if r["code"].startswith(("60", "68"))]
        elif key == "shenzhen":
            selected = [r for r in rows if r["code"].startswith(("00", "30"))]
        elif key == "chinext":
            selected = [r for r in rows if r["code"].startswith("30")]
        else:
            selected = [r for r in rows if r["code"].startswith("68")]
        result[key] = _trin_group(selected, label, scope)
    return {"date": date_value, "source": "tencent_quote_scan", "method": "Arms/TRIN = (上涨家数/下跌家数) ÷ (上涨成交额/下跌成交额)，成交额使用同一行情源；TRIN<1表示成交额相对偏向上涨，TRIN>1表示相对偏向下跌。", "excluded": excluded, "groups": result,
            "official_constituents": False, "quality": "fresh" if rows else "unavailable"}


def next_session(day, schedule):
    day += timedelta(days=1)
    while not schedule.is_trading_day(day):
        day += timedelta(days=1)
    return day


def classify(row, recent_scores):
    score = row["score"]
    if score < 45 and any(value >= 75 for value in recent_scores):
        return "weakening"
    if score >= 75 and row["weekly_bull"]:
        return "bull"
    if score >= 45 and row["above_ma60"] and row["ret20"] > 0:
        return "repair"
    if score <= 40 and row["ret20"] >= 0 and row["ret5"] > 0:
        return "base"
    if score <= 25 and row["below_ma60"]:
        return "bear"
    return "range"


def confirm_stages(rows, schedule):
    """Replay distinct trading dates, so repeated polling cannot confirm a stage."""
    confirmed, candidate, streak, age, since = "unavailable", None, 0, 0, None
    previous = None
    result = []
    for row in rows:
        day = date.fromisoformat(row["date"])
        if previous and next_session(previous, schedule) != day:
            confirmed, candidate, streak, age, since = "unavailable", None, 0, 0, None
        phase = row["candidate"]
        streak = streak + 1 if phase == candidate else 1
        candidate = phase
        if streak >= CONFIRM_DAYS and confirmed != candidate:
            confirmed, age, since = candidate, 1, row["date"]
        elif confirmed != "unavailable":
            age += 1
        result.append({**row, "phase": confirmed, "label": PHASES[confirmed],
                       "candidate_label": PHASES[candidate], "candidate_days": streak,
                       "duration": age, "since": since, "pending": candidate != confirmed})
        previous = day
    return result


def index_metrics(raw, expected, schedule):
    """Use only closed sessions; completed weekly bars include holiday-shortened weeks."""
    by_day = {}
    for row in raw:
        try:
            day = date.fromisoformat(row["date"])
        except (TypeError, ValueError, KeyError):
            continue
        close = number(row.get("close"))
        if day.isoformat() <= expected and schedule.is_trading_day(day) and close and close > 0:
            by_day[day] = {
                "date": day.isoformat(), "open": number(row.get("open")),
                "high": number(row.get("high")), "low": number(row.get("low")),
                "close": close, "volume": number(row.get("volume")),
            }
    bars = [by_day[day] for day in sorted(by_day)]
    closes = [row["close"] for row in bars]
    weeks, rows, recent_scores = [], [], []
    for i, bar in enumerate(bars):
        day = date.fromisoformat(bar["date"])
        if next_session(day, schedule).isocalendar()[:2] != day.isocalendar()[:2]:
            weeks.append(bar)
        # 250 observations + 20-day MA slope. No short MA substitution.
        if i < 269 or len(weeks) < 24:
            continue
        row = {"date": bar["date"], "open": bar["open"], "high": bar["high"],
               "low": bar["low"], "close": bar["close"], "volume": bar["volume"], "samples": i + 1}
        for period in (60, 120, 250):
            ma = mean(closes[i - period + 1:i + 1])
            old = mean(closes[i - period - 19:i - 19])
            row.update({f"ma{period}": ma, f"ma{period}_slope20": change(ma, old),
                        f"above_ma{period}": bar["close"] > ma, f"ma{period}_rising": ma > old})
        wma = mean(w["close"] for w in weeks[-20:])
        old_wma = mean(w["close"] for w in weeks[-24:-4])
        row.update(weekly_close=weeks[-1]["close"], weekly_date=weeks[-1]["date"], wma20=wma,
                   wma20_slope4=change(wma, old_wma),
                   weekly_bull=weeks[-1]["close"] > wma and wma > old_wma,
                   below_ma60=bar["close"] < row["ma60"], ret5=change(bar["close"], closes[i - 5]),
                   ret20=change(bar["close"], closes[i - 20]),
                   drawdown60=change(bar["close"], max(closes[i - 59:i + 1])))
        row["components"] = [{"label": label, "weight": weight, "met": row[key],
                               "points": weight if row[key] else 0} for key, label, weight in SCORE_RULES]
        row["score"] = sum(item["points"] for item in row["components"])
        volumes = [b["volume"] for b in bars[i - 59:i + 1]]
        volume_ok = all(v is not None and v > 0 for v in volumes)
        row["volume_ratio20"] = volumes[-1] / mean(volumes[-20:]) if volume_ok else None
        row["volume_ratio60"] = volumes[-1] / mean(volumes) if volume_ok else None
        row["candidate"] = classify(row, recent_scores[-20:])
        recent_scores.append(row["score"])
        rows.append(row)
    return confirm_stages(rows, schedule)


def sector_participation(payload, day, expected_sectors):
    groups = defaultdict(list)
    for etf in payload.get("etfs", []):
        sector = etf.get("sector")
        if sector not in expected_sectors or etf.get("quality") != "fresh":
            continue
        point = next((x for x in etf.get("history", []) if x.get("date") == day), None)
        if not point or number(point.get("ma60")) is None or number(point.get("close")) is None:
            continue
        groups[sector].append({**point, "close": number(point["close"]), "ma60": number(point["ma60"])})
    rows = [{"sector": sector, "etfs": len(points),
             "above_ma60_pct": mean(p["close"] > p["ma60"] for p in points) * 100,
             "low_cross_pct": mean(bool(p.get("bottom_confirmed")) for p in points) * 100}
            for sector, points in sorted(groups.items())]
    coverage = len(rows) / len(expected_sectors) if expected_sectors else 0
    return {"date": day, "coverage": coverage, "available": len(rows), "total": len(expected_sectors),
            "above_ma60_pct": mean(r["above_ma60_pct"] for r in rows) if rows else None,
            "low_cross_pct": mean(r["low_cross_pct"] for r in rows) if rows else None,
            "rows": rows, "quality": "fresh" if coverage >= .7 else "partial" if rows else "unavailable"}


def summarize_breadth(quotes, successful_batches, total_batches, include_star, schedule):
    """Count the broad scan before hot-stock ranking, with quote-time provenance."""
    unique = {}
    for q in quotes:
        if (q.stale or not q.code.startswith(("00", "30", "60", "68")) or
                any(number(v) is None for v in (q.price, q.amount, q.pct_change)) or q.price <= 0 or q.amount <= 0):
            continue
        unique[q.code] = q
    groups = defaultdict(list)
    for q in unique.values():
        local = schedule.localize(q.timestamp)
        if schedule.is_trading_day(local):
            groups[local.date().isoformat()].append(q)
    latest = max(groups, default=None)
    rows = groups.get(latest, [])
    count = len(rows)
    changes = [q.pct_change for q in rows]
    stamps = [schedule.localize(q.timestamp) for q in rows]
    closed = bool(stamps) and min(stamp.hour * 60 + stamp.minute for stamp in stamps) >= 15 * 60
    coverage_ok = total_batches > 0 and successful_batches == total_batches and count >= 3000
    trin = trin_stats(quotes, latest)
    return {"date": latest, "source": "tencent_quote_scan", "samples": count,
            "scope": f"沪深A股扫描样本（{'含' if include_star else '不含'}科创板，不含北交所，剔除无成交记录）",
            "quality": "fresh" if closed and coverage_ok else "provisional" if coverage_ok else "partial",
            "successful_batches": successful_batches, "total_batches": total_batches,
            "closed": closed, "advances": sum(x > 0 for x in changes),
            "declines": sum(x < 0 for x in changes), "unchanged": sum(x == 0 for x in changes),
            "advance_pct": sum(x > 0 for x in changes) / count * 100 if count else None,
            "equal_weight_return": mean(changes) if count else None,
            "median_return": median(changes) if count else None,
            "amount": sum(q.amount for q in rows) if count else None,
            "trin": trin,
            "quote_time_min": min(stamps).isoformat() if stamps else None,
            "quote_time_max": max(stamps).isoformat() if stamps else None}


def build_market_phase(context, etfs, breadth, expected, schedule, expected_sectors):
    indexes, histories = [], {}
    for code in INDEX_CODES:
        original = context.get("indexes", {}).get(code, {})
        raw = original.get("phase_bars") or original.get("history") or []
        history = index_metrics(raw, expected, schedule)
        latest = history[-1] if history else {}
        quality = original.get("quality", "unavailable")
        if latest.get("date") != expected and quality == "fresh":
            quality = "stale"
        if not latest:
            quality = "unavailable"
        indexes.append({**latest, "code": code, "name": original.get("name", code), "quality": quality,
                        "source": original.get("source", "--"), "history": history[-80:],
                        "label": latest.get("label", "至少需要270个交易日数据"),
                        "error": original.get("error")})
        histories[code] = {row["date"]: row for row in history}
    dates = sorted(set.intersection(*(set(history) for history in histories.values())))
    history, scores = [], []
    for idx, day in enumerate(dates):
        points = [histories[code][day] for code in INDEX_CODES]
        reference = histories["sh000001"][day]
        row = {"date": day, **{key: reference.get(key) for key in ("open", "high", "low", "close", "volume")},
               "score": mean(p["score"] for p in points),
               "weekly_bull": sum(p["weekly_bull"] for p in points) >= 3,
               "above_ma60": sum(p["above_ma60"] for p in points) >= 3,
               "below_ma60": sum(p["below_ma60"] for p in points) >= 3,
               "ret5": mean(p["ret5"] for p in points), "ret20": mean(p["ret20"] for p in points),
               "drawdown60": mean(p["drawdown60"] for p in points)}
        row["candidate"] = classify(row, scores[-20:])
        sectors = sector_participation(etfs, day, expected_sectors)
        older = sector_participation(etfs, dates[idx - 20], expected_sectors) if idx >= 20 else {}
        same_groups = {r["sector"] for r in sectors["rows"]} == {r["sector"] for r in older.get("rows", [])}
        if (row["score"] >= 65 and row["drawdown60"] >= -10 and same_groups and
                sectors["quality"] == older.get("quality") == "fresh" and
                sectors["above_ma60_pct"] < 45 and older["above_ma60_pct"] - sectors["above_ma60_pct"] >= 15):
            row["candidate"] = "divergence"
        history.append(row)
        scores.append(row["score"])
    history = confirm_stages(history, schedule)
    latest = history[-1] if history else {}
    composite = build_cycle_kline(history)
    ready = all(r["quality"] == "fresh" for r in indexes) and latest.get("date") == expected
    sectors = sector_participation(etfs, expected, expected_sectors)
    sectors["above_ma60_change20"] = None
    if len(dates) > 20 and dates[-1] == expected:
        older_sectors = sector_participation(etfs, dates[-21], expected_sectors)
        if (sectors["quality"] == older_sectors["quality"] == "fresh" and
                {r["sector"] for r in sectors["rows"]} == {r["sector"] for r in older_sectors["rows"]}):
            sectors["above_ma60_change20"] = sectors["above_ma60_pct"] - older_sectors["above_ma60_pct"]
    breadth = dict(breadth or {})
    if breadth.get("date") != expected and breadth.get("quality") == "fresh":
        breadth["quality"] = "stale"
    evidence, limitations = [], []
    if latest:
        evidence.append(f"五指数等权趋势分 {latest['score']:.1f}/100；分数表示趋势强度，不是上涨概率。")
        evidence.append(f"{sum(bool(r.get('above_ma60')) for r in indexes)}/5 个指数高于MA60，"
                        f"{sum(bool(r.get('weekly_bull')) for r in indexes)}/5 个指数已完成周线走强。")
    if sectors["above_ma60_pct"] is not None:
        evidence.append(f"{sectors['available']}/{sectors['total']} 个行业分组有同日有效数据，"
                        f"等权MA60参与率 {sectors['above_ma60_pct']:.1f}%。")
    if breadth.get("quality") == "fresh":
        evidence.append(f"扫描样本上涨 {breadth['advances']} 家、下跌 {breadth['declines']} 家，"
                        f"涨幅中位数 {breadth['median_return']:.2f}%。")
    else:
        limitations.append("市场宽度尚无同日完整收盘样本；已有盘中、部分或旧样本仅作参考。")
    if not ready:
        limitations.append("部分指数缺少长期历史、抓取失败或日期滞后，暂停当前综合阶段判断。")
    if sectors["quality"] != "fresh":
        limitations.append("行业ETF有效覆盖不足70%，无法可靠识别高位分化。打开ETF页面或等待监控刷新后更新。")
    if any(r.get("volume_ratio20") is None for r in indexes):
        limitations.append("部分指数尚无成交量历史，等待新版本监控刷新。")
    if not schedule.holidays:
        limitations.append("尚未配置交易节假日；缺失工作日会保守地中断连续确认计数，阶段持续天数可能偏短。")
    limitations.extend([
        "全市场站上MA60/MA120比例、新高新低家数与涨跌家数累积线尚无完整历史，未纳入判断。",
        "量能和样本宽度是辅助证据；阶段主规则使用指数趋势，分化规则另用行业ETF参与率。",
        "阶段名称是规则观察，不是已验证的牛熊结论或买入指令；持续天数仅在当前历史窗口内回放。",
    ])
    return {**latest, "phase": latest.get("phase", "unavailable") if ready else "unavailable",
            "label": latest.get("label", PHASES["unavailable"]) if ready else PHASES["unavailable"],
            "quality": "fresh" if ready else "unavailable", "expected_date": expected,
            "evidence_quality": "complete" if ready and sectors["quality"] == "fresh" and breadth.get("quality") == "fresh"
                                and all(r.get("volume_ratio20") is not None for r in indexes) else "partial",
            "observed_at": context.get("observed_at"), "version": "market-phase-v1",
            "indexes": indexes, "sectors": sectors, "breadth": breadth, "history": history[-160:],
            **composite,
            "evidence": evidence, "limitations": limitations, "rules": PHASE_RULES,
            "score_rules": [{"label": label, "weight": weight} for _, label, weight in SCORE_RULES],
            "confirmation_days": CONFIRM_DAYS,
            "next_conditions": ["趋势修复：趋势分≥45、至少3/5指数高于MA60、平均20日涨幅>0。",
                                "趋势扩张：趋势分≥75且至少3/5指数的已完成周线走强。",
                                "风险加深：趋势分≤25且至少3/5指数低于MA60。以上均需连续3个交易日确认。"]}


def build_cycle_kline(history):
    """Real Shanghai OHLC with composite stages; never synthesize missing bars."""
    if not history:
        return {"cycle_start": None, "cycle_start_reason": "长期历史不足",
                "cycle_kline": [], "cycle_segments": []}
    bull = [i for i, row in enumerate(history) if row.get("phase") == "bull"]
    if bull:
        end = bull[-1]
        boundary = max((i for i in range(end) if history[i].get("phase") == "bear"), default=-1)
        start = next(i for i in range(boundary + 1, end + 1)
                     if history[i].get("phase") in {"repair", "bull"})
        located = boundary >= 0
        reason = ("规则启动日：前一段熊市后首次确认趋势修复或扩张，且随后已确认扩张；不等同于事后最低点"
                  if located else "窗口内已有上涨阶段，但缺少此前熊市边界，无法确定本轮起点")
        if not located:
            start = 0
    else:
        # If the current available window starts after the bull transition,
        # show all available confirmed stages and label that limitation.
        start = 0
        located = False
        reason = "当前窗口未找到已确认的趋势扩张阶段，暂从可用历史起点展示"
    rows = []
    for row in history[start:]:
        values = {key: number(row.get(key)) for key in ("open", "high", "low", "close")}
        valid = (all(v is not None and v > 0 for v in values.values()) and
                 values["low"] <= min(values["open"], values["close"]) <=
                 max(values["open"], values["close"]) <= values["high"])
        rows.append({"date": row["date"], **values, "ohlc_available": valid,
                     "phase": row.get("phase", "unavailable"), "label": row.get("label", PHASES["unavailable"]),
                     "candidate_label": row.get("candidate_label", ""), "score": row.get("score")})
    segments = []
    for row in rows:
        if not segments or segments[-1]["phase"] != row["phase"]:
            segments.append({"phase": row["phase"], "label": row["label"], "start": row["date"], "end": row["date"], "days": 1})
        else:
            segments[-1]["end"], segments[-1]["days"] = row["date"], segments[-1]["days"] + 1
    return {"cycle_start": rows[0]["date"] if rows and located else None,
            "cycle_display_start": rows[0]["date"] if rows else None,
            "cycle_start_reason": reason, "cycle_reference": "上证指数 sh000001 · 真实指数点位",
            "cycle_kline": rows, "cycle_segments": segments}
