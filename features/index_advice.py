"""Conditional index-level observations, recomputed from available snapshots."""
from datetime import datetime, time, timedelta
from statistics import mean

from data.index_regime import completed_session
from features.market_phase import number


GROUPS = {"sh000001": "shanghai", "sz399001": "shenzhen", "sz399006": "chinext",
          "sh000688": "star", "sh000300": "total"}


def recent_stamp(value, now, schedule):
    try:
        stamp = schedule.localize(datetime.fromisoformat(str(value)))
        return stamp.date() == now.date() and 0 <= (now - stamp).total_seconds() <= 1800
    except (TypeError, ValueError):
        return False


def recent_quote_stamp(value, now, schedule):
    if recent_stamp(value, now, schedule):
        return True
    # There is no new trade during the 11:30–13:00 lunch break. The last
    # morning bar remains the valid current quote until the afternoon session
    # starts; do not mark the estimate stale merely because the clock paused.
    local = schedule.localize(now)
    if not (time(11, 30) <= local.time() < time(13, 0)):
        return False
    try:
        stamp = schedule.localize(datetime.fromisoformat(str(value)))
        return stamp.date() == local.date() and time(11, 20) <= stamp.time() <= time(11, 30)
    except (TypeError, ValueError):
        return False


def index_advice(row, breadth, now, schedule):
    now = schedule.localize(now)
    expected = completed_session(now, schedule).isoformat()
    today = now.date().isoformat()
    live_session = schedule.is_trading_day(now) and time(9, 30) <= now.time().replace(tzinfo=None) < time(15, 5)
    result = {"action": "数据不足，暂停今日建议", "quality": "unavailable", "levels": None,
              "reasons": [], "calculated_at": now.isoformat(),
              "next_refresh_at": (now + timedelta(minutes=30)).isoformat(),
              "daily_date": row.get("date"), "source": row.get("source"),
              "period": "盘中观察" if live_session else "收盘参考 / 下个交易日观察",
              "rule": "参考点位均为指数点数，不是ETF价格；规则未经收益回测，条件成立也不保证反弹。"}
    technical = row.get("technical") or {}
    latest = technical.get("latest") or {}
    raw = row.get("phase_bars") or technical.get("history") or []
    bars = sorted({b["date"]: b for b in raw if b.get("date") and b["date"] <= expected}.values(), key=lambda b: b["date"])
    if (row.get("quality") != "fresh" or row.get("date") != expected or technical.get("quality") != "fresh"
            or latest.get("date") != expected or len(bars) < 21 or bars[-1]["date"] != expected):
        result["reasons"] = ["日线过期、抓取失败或历史不足，等待监控更新。"]
        return result
    window = bars[-21:-1]
    lows, highs = [number(b.get("low")) for b in window], [number(b.get("high")) for b in window]
    closes = [number(b.get("close")) for b in bars[-10:]]
    if not all(v is not None and v > 0 for v in lows + highs + closes):
        result["reasons"] = ["缺少真实日K高低价，无法计算参考点位。"]
        return result
    price, price_date = number(row.get("close")), row.get("date")
    if live_session:
        live = row.get("daily_provisional") or {}
        if (live.get("quality") != "provisional" or live.get("date") != today
                or not recent_stamp(live.get("fetched_at"), now, schedule)
                or (live.get("quote_time") and not recent_quote_stamp(live["quote_time"], now, schedule))):
            result["reasons"] = ["盘中缺少30分钟内获取的当日日线预估，暂停今日点位建议。"]
            return result
        price, price_date = number(live.get("close")), live.get("quote_time") or live.get("fetched_at")
        result["price_source"] = live.get("source") or result["source"]
    if price is None or price <= 0:
        return result
    ma5, ma10 = mean(closes[-5:]), mean(closes)
    support, resistance = min(lows), max(highs)
    trigger = max(ma5, ma10)
    result.update(quality="provisional" if live_session else "fresh", price=price, price_at=price_date,
                  levels={"support": support, "confirmation": trigger, "resistance": resistance,
                          "invalidation": support, "ma5": ma5, "ma10": ma10})
    group = (breadth.get("trin") or {}).get("groups", {}).get(GROUPS.get(row.get("code")), {})
    breadth_day = today if live_session else expected
    breadth_ok = (breadth.get("date") == breadth_day and (breadth.get("trin") or {}).get("date") == breadth_day
                  and breadth.get("quality") in ({"fresh", "provisional"} if live_session else {"fresh"}))
    if live_session:
        breadth_ok = breadth_ok and recent_stamp(breadth.get("quote_time_min"), now, schedule)
    trin, up, down = (number(group.get(k)) for k in ("trin", "advances", "declines"))
    breadth_ok = breadth_ok and all(v is not None and v > 0 for v in (trin, up, down))
    participation = breadth_ok and trin < 1 and up > down
    signal = row
    if live_session:
        live_k = number((row.get("daily_provisional") or {}).get("k"))
        live_d = number((row.get("daily_provisional") or {}).get("d"))
        if live_k is not None and live_d is not None:
            signal = row.get("daily_provisional") or row
    k, d, rsi = number(signal.get("k")), number(signal.get("d")), number(latest.get("rsi14"))
    momentum = all(v is not None for v in (k, d, rsi)) and k > d and 30 <= rsi <= 70
    trend, event = latest.get("trend"), latest.get("event")
    kdj_label = "日线预估K/D" if signal is not row else "收盘K/D"
    reasons = [f"收盘日线趋势：{latest.get('trend_label', '未知')}；{kdj_label} {k:.2f}/{d:.2f}；收盘RSI14 {rsi:.2f}。"] if all(v is not None for v in (k,d,rsi)) else ["KDJ或RSI数据不足。"]
    reasons.append("威克夫：" + latest.get("event_label", "量价数据不足") + "，候选事件不等于底部确认。")
    if breadth_ok:
        reasons.append(f"市场样本 TRIN {trin:.2f}，上涨{up:.0f}/下跌{down:.0f}；" + ("家数与相对成交额配合。" if participation else "市场宽度条件未齐，低TRIN不能单独抄底。"))
    else:
        reasons.append("TRIN/市场宽度缺失、过期或不完整，暂停试仓条件确认。")
    if row.get("code") == "sh000300":
        reasons.append("沪深300使用沪深总样本TRIN作环境参考，并非300只成分股统计。")
    if price < support or event in {"ut", "sow"}:
        action = "持仓减仓观察；空仓等待止跌"
    elif trend == "down":
        action = "下行趋势，等待止跌；反弹到压力位观察减仓"
    elif participation and momentum and price > trigger and latest.get("wyckoff_quality") == "available":
        action = "条件配合，等待回踩确认后小仓试仓"
    elif trend == "up":
        action = "趋势偏强，持仓观察；新仓等待回踩、不追高"
    else:
        action = "条件未齐，等待突破或回踩确认"
    result.update(action=action, reasons=reasons,
                  buy_condition="站上确认位后回踩守住，RSI≥30、K>D且市场涨多跌少/TRIN<1；下行趋势先等待止跌。",
                  sell_condition="反弹到压力位出现受阻或量价转弱，再观察减仓；收盘失守失效位且不能收回，撤销支撑假设。",
                  level_basis="支撑/压力取最近收盘日前20根日K最低/最高；确认位取收盘MA5与MA10较高者。突破旧压力位后须重新评估，不能机械止盈。")
    return result
