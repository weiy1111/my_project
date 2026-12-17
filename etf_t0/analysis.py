"""Daily exploratory analysis of the 513310 factor recordings.

Read-only. Every section degrades to a short note when the needed columns
or enough samples are missing (e.g. days recorded before a symbol was added).
The grid replay is illustrative only: parameters are not back-tested.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np
import pandas as pd

from .report import FACTORS, TARGET

A_WEIGHTS = {s: w for s, _, g, w in FACTORS if g == "A股权重" and w}
K_WEIGHTS = {s: w for s, _, g, w in FACTORS if g == "韩股权重" and w}
ROUND_TRIP_COST_PCT = 0.054  # two one-tick spreads at ~3.7 CNY; fees are negligible by comparison


def latest_day(db_path: str | Path) -> str | None:
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        return conn.execute("SELECT MAX(substr(observed_at, 1, 10)) FROM quotes WHERE symbol=?", (TARGET,)).fetchone()[0]


def load_day(db_path: str | Path, day: str) -> pd.DataFrame:
    nxt = str((pd.Timestamp(day) + pd.Timedelta(days=1)).date())
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        raw = pd.read_sql("SELECT * FROM quotes WHERE observed_at >= ? AND observed_at < ? ORDER BY observed_at",
                          conn, params=(day, nxt))
    raw["ts"] = pd.to_datetime(raw["observed_at"].str[:19])
    return raw


def _panel(raw: pd.DataFrame) -> pd.DataFrame:
    """10-second forward-filled panel: one price column per symbol plus ETF fields."""
    wide = raw.pivot_table(index="ts", columns="symbol", values="price", aggfunc="last")
    etf = raw[raw.symbol == TARGET].drop_duplicates("ts", keep="last").set_index("ts")
    fields = ["iopv", "premium_pct", "nav", "bid1", "ask1", "volume", "amount", "prev_close"]
    wide = wide.join(etf[fields], how="outer").sort_index().ffill()
    return wide.resample("10s").last().ffill()


def _returns(frame: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    r = np.log(frame[cols]).diff() * 100
    for name, weights in (("A_basket", A_WEIGHTS), ("K_basket", K_WEIGHTS)):
        present = {c: w for c, w in weights.items() if c in r}
        if len(present) == len(weights):
            r[name] = sum(r[c] * w for c, w in present.items()) / sum(present.values())
    return r


def _ols(y: str, xs: list[str], data: pd.DataFrame) -> tuple[np.ndarray, float]:
    data = data.dropna(subset=[y] + xs)
    X = np.column_stack([np.ones(len(data))] + [data[c] for c in xs])
    beta, *_ = np.linalg.lstsq(X, data[y], rcond=None)
    total = ((data[y] - data[y].mean()) ** 2).sum()
    r2 = 1 - ((data[y] - X @ beta) ** 2).sum() / total if total else float("nan")
    return beta[1:], r2


def _grid_replay(sess: pd.DataFrame, step_pct: float, levels: int = 5, start: str = "09:45",
                 stop_add: str = "14:50") -> dict | None:
    """Buy-side grid around the 09:45 VWAP; each lot exits one step above its buy level."""
    data = sess.between_time(start, "15:00").dropna(subset=["bid1", "ask1"])
    data = data[(data["bid1"] > 0) & (data["ask1"] > 0)]  # quotes after the close carry a zero book
    if data.empty or not data["volume"].iloc[0]:
        return None
    center = data["amount"].iloc[0] / data["volume"].iloc[0]
    step = round(center * step_pct / 100, 3)
    stop = pd.Timestamp(stop_add).time()
    held: list[tuple[float, float]] = []
    trades, pnl = [], 0.0
    for ts, row in data.iterrows():
        bid, ask = row["bid1"], row["ask1"]
        if held and bid >= round(held[-1][1] + step, 3):
            buy_px, level = held.pop()
            pnl += bid - buy_px
            trades.append((ts.time(), "卖", bid, level))
            continue
        nxt = round(center - step * (len(held) + 1), 3)  # grid levels sit on the 0.001 price tick
        if len(held) < levels and ts.time() < stop and ask <= nxt:
            held.append((ask, nxt))
            trades.append((ts.time(), "买", ask, nxt))
    open_pnl = sum(data["bid1"].iloc[-1] - p for p, _ in held)
    return {"center": center, "step": step, "trades": trades, "pnl_pct": pnl / center * 100,
            "open_lots": len(held), "open_pct": open_pnl / center * 100}


def _halt_mask(s10: pd.DataFrame) -> pd.Series:
    """True for continuous-session samples with an empty order book (suspension).

    During a suspension the quote keeps the last price, so price-based statistics
    would treat a frozen price as real trading. The closing minute is excluded:
    the book legitimately empties right after 15:00.
    """
    t = s10.index.time
    in_session = (((t >= pd.Timestamp("09:30:10").time()) & (t <= pd.Timestamp("11:30").time()))
                  | ((t >= pd.Timestamp("13:00:10").time()) & (t < pd.Timestamp("14:59:30").time())))
    empty = (s10["bid1"].fillna(0) <= 0) & (s10["ask1"].fillna(0) <= 0)
    return pd.Series(in_session & empty.to_numpy(), index=s10.index)


def _periods(mask: pd.Series, min_samples: int = 3) -> list[tuple[pd.Timestamp, pd.Timestamp]]:
    runs, start, count, last = [], None, 0, None
    for ts, flag in mask.items():
        if flag:
            start = ts if start is None else start
            count, last = count + 1, ts
        elif start is not None:
            if count >= min_samples:
                runs.append((start, last))
            start, count = None, 0
    if start is not None and count >= min_samples:
        runs.append((start, last))
    return runs


def _prepare(db_path: str | Path, day: str) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, list]:
    """Load one day; return (raw rows, 10 s panel, continuous-session panel, suspensions)."""
    raw = load_day(db_path, day)
    s10 = _panel(raw)
    halted = _halt_mask(s10)
    halts = _periods(halted)
    # A frozen price is not a trade: blank ETF price fields while suspended.
    s10.loc[halted, [TARGET, "premium_pct", "bid1", "ask1"]] = np.nan
    sess = s10.between_time("09:30:10", "15:00:00").dropna(subset=[TARGET, "iopv"])
    return raw, s10, sess, halts


def _previous_nav(db_path: str | Path, day: str) -> tuple[str, float] | None:
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        row = conn.execute("SELECT date, nav FROM nav_history WHERE fund_code='513310' AND date < ? "
                           "ORDER BY date DESC LIMIT 1", (day,)).fetchone()
    return (row[0], row[1]) if row else None


def premium_rhythm(db_path: str | Path, day: str, prepared=None) -> dict | None:
    """When the premium peaks and bottoms within the day, and what that did to the price.

    Uses continuous-session minutes only (09:30–11:30, 13:00–14:57); suspended
    minutes and the closing auction are excluded.
    """
    raw, _s10, sess, halts = prepared or _prepare(db_path, day)
    m = sess["premium_pct"].resample("1min").last().dropna()
    m = m[(m.index.time <= pd.Timestamp("11:30").time()) | (m.index.time >= pd.Timestamp("13:00").time())]
    m = m.between_time("09:30", "14:57")
    if len(m) < 10:
        return None
    price = sess[TARGET].resample("1min").last()
    iopv = sess["iopv"].resample("1min").last()
    am, pm = m.between_time("09:30", "11:30"), m.between_time("13:00", "14:57")
    peak, low, last = m.idxmax(), m.idxmin(), m.index[-1]
    prev = _previous_nav(db_path, day)
    # Before 09:15 the quote still describes the previous session, whose
    # prev_close is two days old; use the value seen during today's session.
    etf_rows = raw[(raw.symbol == TARGET) & (raw.ts.dt.time >= pd.Timestamp("09:15").time())]
    prev_close = etf_rows["prev_close"].dropna()
    prev_premium = None
    if prev and len(prev_close) and prev[1]:
        prev_premium = round((float(prev_close.iloc[-1]) / prev[1] - 1) * 100, 2)
    recorded_from = raw.loc[raw.symbol == TARGET, "ts"].min()
    return {
        "date": day,
        "first_time": m.index[0].strftime("%H:%M"), "first": m.iloc[0],
        "peak_time": peak.strftime("%H:%M"), "peak": m[peak],
        "low_time": low.strftime("%H:%M"), "low": m[low],
        "last_time": last.strftime("%H:%M"), "last": m[last],
        "am_mean": am.mean() if len(am) else None,
        "pm_mean": pm.mean() if len(pm) else None,
        "peak_in_am": peak.time() <= pd.Timestamp("11:30").time(),
        "low_in_pm": low.time() >= pd.Timestamp("13:00").time(),
        "peak_to_last_price": (price[last] / price[peak] - 1) * 100,
        "peak_to_last_iopv": (iopv[last] / iopv[peak] - 1) * 100,
        # Complete = recorded from before the open through the close (a suspension is fine).
        "complete": (recorded_from.time() <= pd.Timestamp("09:31").time()
                     and last.time() >= pd.Timestamp("14:50").time()),
        "halts": [(s.strftime("%H:%M"), e.strftime("%H:%M")) for s, e in halts],
        "prev_nav_date": prev[0] if prev else None,
        "prev_close_premium": prev_premium,
    }


def _fmt(value, spec: str = "+.2f", suffix: str = "%") -> str:
    return "--" if value is None or (isinstance(value, float) and np.isnan(value)) else f"{value:{spec}}{suffix}"


def rhythm_summary(db_path: str | Path) -> list[str]:
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        days = [r[0] for r in conn.execute(
            "SELECT DISTINCT substr(observed_at, 1, 10) FROM quotes WHERE symbol=? ORDER BY 1", (TARGET,))]
    out = ["溢价日内节奏汇总（只统计连续竞价时段；停牌和集合竞价已排除）",
           f"{'日期':10s} {'前日收盘溢价':>10s} {'开盘停牌':>12s} {'首个':>12s} {'最高(时间)':>16s} {'最低(时间)':>16s} "
           f"{'上午均值':>8s} {'下午均值':>8s} {'高点到收盘 价格/IOPV':>20s}"]
    complete = []
    for day in days:
        r = premium_rhythm(db_path, day)
        if not r:
            out.append(f"{day:10s} 数据不足")
            continue
        halt = "、".join(f"{s}-{e}" for s, e in r["halts"]) or "无"
        tail = "" if r["complete"] else f"  （记录 {r['first_time']}–{r['last_time']}，不完整，不计入统计）"
        out.append(
            f"{day:10s} {_fmt(r['prev_close_premium'], '.2f'):>10s} {halt:>12s} "
            f"{r['first_time']} {_fmt(r['first'], '.2f'):>6s} {_fmt(r['peak'], '.2f'):>8s}({r['peak_time']}) "
            f"{_fmt(r['low'], '.2f'):>8s}({r['low_time']}) {_fmt(r['am_mean'], '.2f'):>8s} {_fmt(r['pm_mean'], '.2f'):>8s} "
            f"{_fmt(r['peak_to_last_price']):>9s}/{_fmt(r['peak_to_last_iopv'])}{tail}")
        if r["complete"]:
            complete.append(r)
    if complete:
        n = len(complete)
        out.append(f"完整交易日 {n} 天：溢价高点在上午 {sum(r['peak_in_am'] for r in complete)}/{n} 天，"
                   f"低点在下午 {sum(r['low_in_pm'] for r in complete)}/{n} 天；"
                   f"下午均值低于上午 {sum(1 for r in complete if r['am_mean'] is not None and r['pm_mean'] is not None and r['pm_mean'] < r['am_mean'])}/{n} 天；"
                   f"高点到收盘价格下跌 {sum(1 for r in complete if r['peak_to_last_price'] < 0)}/{n} 天")
    out.append("停牌以记录数据中“连续竞价时段盘口为空”判断，请以基金公司公告为准")
    return out


def analyze(db_path: str | Path, day: str | None = None) -> list[str]:
    day = day or latest_day(db_path)
    if not day:
        return ["记录文件中还没有 513310 行情"]
    out: list[str] = []
    say = out.append
    rule = "=" * 72

    prepared = _prepare(db_path, day)
    raw, s10, sess, halts = prepared
    if len(sess) < 30:
        return [f"{day}: 交易时段只有 {len(sess)} 个 10 秒样本，数据不足"]

    # 0. overview ------------------------------------------------------------
    say(f"{rule}\n0. {day} 概况")
    for start, end in halts:
        say(f"注意：{start.time()}–{end.time()} 无成交、无盘口（疑似停牌），这段时间的价格和溢价已从分析中排除")
    px, pr = sess[TARGET], sess["premium_pct"]
    pc = sess["prev_close"].iloc[0]
    late_start = sess.index[0].time() > pd.Timestamp("09:35").time()
    if late_start:
        say(f"注意：当日首个有效成交样本在 {sess.index[0].time()}，下面的“开/高/低”只代表之后的时段")
    say(f"513310 昨收 {pc}  {'首个有效价' if late_start else '开'} {px.iloc[0]}  高 {px.max()}  低 {px.min()}  "
        f"收 {px.iloc[-1]}  涨跌 {(px.iloc[-1] / pc - 1) * 100:+.2f}%  振幅 {(px.max() / px.min() - 1) * 100:.2f}%")
    say(f"成交额 {sess['amount'].iloc[-1] / 1e8:.1f} 亿  IOPV {sess['iopv'].iloc[0]:.4f} → {sess['iopv'].iloc[-1]:.4f}"
        f"（较昨日净值 {(sess['iopv'].iloc[-1] / sess['nav'].iloc[-1] - 1) * 100:+.2f}%）")
    say(f"溢价 开 {pr.iloc[0]:+.2f}%  收 {pr.iloc[-1]:+.2f}%  最低 {pr.min():+.2f}%（{pr.idxmin().time()}）  "
        f"最高 {pr.max():+.2f}%（{pr.idxmax().time()}）  中位 {pr.median():+.2f}%")
    half = sess.resample("30min").last()[[TARGET, "premium_pct"]].dropna()
    say("每 30 分钟（价格/溢价）: " + "  ".join(f"{t:%H:%M} {r[TARGET]:.3f}/{r.premium_pct:+.1f}%"
                                        for t, r in half.iterrows()))
    last_pct = raw.groupby("symbol")["pct_change"].last()
    labels = {s: label for s, label, _, _ in FACTORS}
    say("全天涨跌: " + "  ".join(f"{labels.get(s, s)} {last_pct[s]:+.2f}%" for s in
                              ("b_KOSPI", "kr000660", "kr005930", "sh512480", "hf_NQ", "fx_susdkrw")
                              if s in last_pct and pd.notna(last_pct[s])))
    holdings = [s for s in list(A_WEIGHTS) + list(K_WEIGHTS) if s in s10]
    if len(holdings) < len(A_WEIGHTS) + len(K_WEIGHTS):
        say(f"注意：当日只记录到 {len(holdings)}/{len(A_WEIGHTS) + len(K_WEIGHTS)} 只持仓股，组合相关分析会跳过")
    else:
        first = raw[raw.symbol.isin(holdings)].groupby("symbol")["ts"].min().max()
        say(f"持仓股完整记录起点：{first.time()}")

    # 1. what explains IOPV --------------------------------------------------
    say(f"{rule}\n1. IOPV 由什么解释（韩股和 A 股同时交易的时段）")
    base = [c for c in ("iopv", TARGET, "sh512480", "sh588200", "sh512800", "b_KOSPI", "fx_susdkrw") if c in s10]
    both = s10.resample("1min").last().between_time("09:31", "14:30").dropna(subset=["iopv"] + holdings)
    R = _returns(both, base + holdings).dropna(subset=["iopv"] + holdings)
    if len(R) < 30:
        say(f"样本只有 {len(R)} 分钟，跳过")
    else:
        say(f"分钟收益样本 {len(R)}，95% 显著阈值约 ±{2 / np.sqrt(len(R)):.2f}")
        for xs in (["sh512480"], ["A_basket"], ["K_basket"], ["A_basket", "K_basket"],
                   ["A_basket", "K_basket", "fx_susdkrw"]):
            if all(c in R for c in xs):
                b, r2 = _ols("iopv", xs, R)
                say(f"  分钟级 IOPV ~ {' + '.join(f'{c}×{v:.2f}' for c, v in zip(xs, b)):42s} R²={r2:.2f}")
        corr = R.corr()["iopv"].drop("iopv").sort_values(ascending=False)
        say("  与 IOPV 分钟收益相关: " + ", ".join(f"{labels.get(k, k)} {v:+.2f}" for k, v in corr.items()))
        lv5 = s10.resample("5min").last().between_time("09:35", "14:30").dropna(subset=["iopv"] + holdings)
        if len(lv5) >= 10 and "A_basket" in R and "K_basket" in R:
            lv = np.log(lv5 / lv5.iloc[0]) * 100
            lv["A_basket"] = sum(lv[c] * w for c, w in A_WEIGHTS.items()) / sum(A_WEIGHTS.values())
            lv["K_basket"] = sum(lv[c] * w for c, w in K_WEIGHTS.items()) / sum(K_WEIGHTS.values())
            b, r2 = _ols("iopv", ["A_basket", "K_basket"], lv)
            say(f"  累计走势（5 分钟水平）IOPV ~ A_basket×{b[0]:.2f} + K_basket×{b[1]:.2f}  R²={r2:.2f}")
    late = s10.resample("1min").last().between_time("14:32", "15:00").dropna(subset=["iopv"])
    a_cols = [c for c in A_WEIGHTS if c in late]
    if len(a_cols) == len(A_WEIGHTS) and len(late) > 10:
        RL = _returns(late, ["iopv"] + a_cols).dropna()
        b, r2 = _ols("iopv", ["A_basket"], RL)
        say(f"  14:30 后（韩股收盘）IOPV ~ A_basket×{b[0]:.2f}  R²={r2:.2f}  样本 {len(RL)}")

    # 2. lead-lag ------------------------------------------------------------
    say(f"{rule}\n2. 领先滞后（lag>0 表示因子先于 ETF 价格变动）")
    for freq, lags in (("1min", range(-2, 4)), ("30s", range(-2, 5)), ("10s", range(-2, 7))):
        x = s10.resample(freq).last().between_time("09:31", "15:00").dropna(subset=["iopv"])
        r = _returns(x, [c for c in [TARGET, "iopv", "sh512480"] + holdings if c in x]).dropna(subset=[TARGET, "iopv"])
        if len(r) < 30:
            continue
        say(f" [{freq}] 样本 {len(r)}  显著阈值 ±{2 / np.sqrt(len(r)):.2f}")
        for f in ("iopv", "A_basket", "K_basket", "sh512480", "sh512800"):
            if f in r:
                say(f"   {f:9s} " + " ".join(f"{lag:+d}:{r[TARGET].corr(r[f].shift(lag)):+.2f}" for lag in lags))

    # 3. premium deviation ---------------------------------------------------
    say(f"{rule}\n3. 溢价偏离与回归（相对 30 分钟滚动中位数）")
    dev = pr - pr.rolling("30min").median()
    m = dev.resample("1min").last().dropna()
    ac = [m.autocorr(k) for k in (1, 3, 5, 10, 20)]
    say(f"  偏离标准差 {m.std():.2f} 个百分点  最大 {m.abs().max():.2f}  自相关 1/3/5/10/20 分钟 = "
        + ", ".join(f"{a:.2f}" for a in ac)
        + (f"  → 半衰期约 {np.log(.5) / np.log(ac[0]):.1f} 分钟" if 0 < ac[0] < 1 else ""))
    fwd = np.log(px).shift(-30) - np.log(px)  # 5 minutes ahead (30 × 10 s)
    def avg(series: pd.Series) -> str:
        return f"{series.mean() * 100:+.3f}%" if len(series) else "--"

    for th in (0.3, 0.5):
        lo, hi = fwd[dev < -th].dropna(), fwd[dev > th].dropna()
        say(f"  偏离 < -{th}: {len(lo)} 个 10 秒点，之后 5 分钟平均 {avg(lo)}  |  "
            f"偏离 > +{th}: {len(hi)} 个点，之后 5 分钟平均 {avg(hi)}")
    say(f"  参考：一次买卖往返成本约 {ROUND_TRIP_COST_PCT}%；相邻 10 秒点高度重叠，独立事件远少于点数")

    # 4. volatility / day type -------------------------------------------------
    say(f"{rule}\n4. 波动和行情类型")
    r1 = np.log(px.resample("1min").last()).diff().dropna() * 100
    b5 = px.resample("5min").agg(["max", "min"]).dropna()
    p5 = px.resample("5min").last().dropna()
    eff = abs(p5.iloc[-1] - p5.iloc[0]) / p5.diff().abs().sum() if len(p5) > 1 else float("nan")
    say(f"  1 分钟收益标准差 {r1.std():.3f}%  5 分钟平均振幅 {((b5['max'] / b5['min'] - 1) * 100).mean():.2f}%  "
        f"效率系数（5 分钟）{eff:.2f}（接近 0 震荡，接近 1 单边）")
    orb, rest = px.between_time("09:30", "10:00"), px.between_time("10:00:10", "15:00")
    if len(orb) and len(rest):
        breaks = [n for n, ok in (("向上突破", rest.max() > orb.max()), ("向下突破", rest.min() < orb.min())) if ok]
        say(f"  开盘 30 分钟区间 {orb.min():.3f} ~ {orb.max():.3f}；之后 {rest.min():.3f} ~ {rest.max():.3f} → "
            f"{'、'.join(breaks) or '未突破'}")
    book = sess[(sess["bid1"] > 0) & (sess["ask1"] > 0)]
    # The lunch break has no new quotes; forward-filled rows would repeat the 11:30 spread.
    lunch = (book.index.time > pd.Timestamp("11:30").time()) & (book.index.time < pd.Timestamp("13:00").time())
    book = book[~lunch]
    tick = (book["ask1"] - book["bid1"]).round(3)
    say(f"  买卖价差 1 个价位的时间占 {(tick == 0.001).mean() * 100:.0f}%")

    # 5. grid replay -----------------------------------------------------------
    say(f"{rule}\n5. 网格回放（示意：9:45 VWAP 为中心、只做买入档，参数未经回测）")
    for step_pct in (0.6, 0.9, 1.2):
        res = _grid_replay(sess, step_pct)
        if not res:
            say("  数据不足，跳过")
            break
        buys = sum(1 for t in res["trades"] if t[1] == "买")
        say(f"  间距 {step_pct}%（{res['step']:.3f} 元，中心 {res['center']:.3f}）：买 {buys} 次 卖 "
            f"{len(res['trades']) - buys} 次，已完成往返 {res['pnl_pct']:+.2f}%·档，收盘未平 {res['open_lots']} 档"
            f"（浮动 {res['open_pct']:+.2f}%·档）")

    # 6. premium rhythm ----------------------------------------------------------
    say(f"{rule}\n6. 溢价日内节奏（连续竞价时段，停牌和集合竞价已排除）")
    r = premium_rhythm(db_path, day, prepared)
    if not r:
        say("  数据不足，跳过")
        return out
    halt = "、".join(f"{s}–{e}" for s, e in r["halts"]) or "无"
    say(f"  前一交易日（{r['prev_nav_date'] or '--'}）收盘溢价 {_fmt(r['prev_close_premium'])}；当日停牌：{halt}")
    say(f"  首个 {r['first_time']} {_fmt(r['first'])}  最高 {_fmt(r['peak'])}（{r['peak_time']}）  "
        f"最低 {_fmt(r['low'])}（{r['low_time']}）  最新 {_fmt(r['last'])}（{r['last_time']}）")
    say(f"  上午均值 {_fmt(r['am_mean'])}  下午均值 {_fmt(r['pm_mean'])}  "
        f"高点在上午：{'是' if r['peak_in_am'] else '否'}  低点在下午：{'是' if r['low_in_pm'] else '否'}")
    say(f"  从溢价高点到最新：价格 {_fmt(r['peak_to_last_price'])}  IOPV {_fmt(r['peak_to_last_iopv'])}"
        + ("" if r["complete"] else "（当日记录不完整或尚未收盘）"))
    say("  跨日汇总：python -m scripts.analyze_etf_t0 --summary")
    return out
