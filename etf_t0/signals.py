"""Paper (simulated) trading signals for 513310: the morning premium-rhythm strategy.

The same engine runs live (fed by the recorder every cycle) and in replay
(fed by recorded rows), so replay results describe exactly what live mode
would have done. Fills are simulated: buy at ask1, sell at bid1. Nothing here
places orders; signals are only stored and optionally sent to Feishu.

Parameters are starting values chosen from four recorded days (2026-12-11..16)
and have not been validated out of sample.
"""
from __future__ import annotations

import logging
import math
import queue
import statistics
import threading
from collections import deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dtime, timedelta
from typing import Any, Callable, Iterable

from .report import FACTORS, TARGET

logger = logging.getLogger(__name__)

A_WEIGHTS = {s: w for s, _, g, w in FACTORS if g == "A股权重" and w}
K_WEIGHTS = {s: w for s, _, g, w in FACTORS if g == "韩股权重" and w}


def _t(text: str) -> dtime:
    return dtime.fromisoformat(text)


@dataclass(frozen=True)
class SignalConfig:
    # Entry: both holdings baskets rising over 5 minutes, premium not chasing.
    a_up_5m: float = 0.2            # A-share basket 5-minute change, %
    k_up_5m: float = 0.0            # Korean basket 5-minute change, %
    premium_from_low: float = 1.0   # max distance above today's tradable premium low, percentage points
    premium_cap: float = 13.5       # never open above this premium, %
    # Exit: first condition met wins.
    stop_loss: float = -0.8         # % from simulated entry price
    a_drop_1m: float = -0.3         # A-share basket 1-minute change, % (it leads the ETF by 10-30 s)
    spike_1m: float = 0.5           # premium rise within 1 minute, percentage points
    spike_vs_median: float = 0.5    # premium above its 30-minute median, percentage points ...
    spike_min_gain: float = 0.3     # ... and at least this far above the entry premium (a spike after entry)
    premium_gain: float = 1.0       # premium rise since entry, percentage points
    min_hold_seconds: float = 180.0  # discretionary exits wait this long; stop loss and time exit never wait
    # Time windows (Beijing time).
    entry_start: dtime = _t("09:30")
    last_entry: dtime = _t("11:00")
    force_exit: dtime = _t("11:25")
    max_trades_per_day: int = 1
    stale_seconds: float = 120.0    # a source older than this blocks new entries


@dataclass
class Signal:
    day: str
    ts: str
    kind: str                     # entry / exit / warn
    reason: str
    price: float | None = None
    premium: float | None = None
    iopv: float | None = None
    ret_pct: float | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    @property
    def event_id(self) -> str:
        return f"t0sim:{self.day}:{self.kind}:{self.ts[11:19]}"


def in_continuous_session(t: dtime) -> bool:
    return _t("09:30") <= t <= _t("11:30") or _t("13:00") <= t <= _t("14:57")


class PaperSignalEngine:
    def __init__(self, config: SignalConfig | None = None, store=None,
                 notify: Callable[[Signal], None] | None = None) -> None:
        self.config = config or SignalConfig()
        self.store = store
        self.notify = notify
        self.day: str | None = None

    # -- day state ------------------------------------------------------------
    def _reset(self, day: str) -> None:
        self.day = day
        self.latest: dict[str, dict] = {}
        self.source_seen: dict[str, datetime] = {}
        self.history: deque = deque()       # (ts, A, K, premium | None)
        self.premium_low: float | None = None
        self.premium_high: float | None = None
        self.trades = 0
        self.position: dict | None = None
        self.halt_warned = False
        if self.store is not None:
            self._restore(self.store.signals_for_day(day))

    def _restore(self, rows: Iterable[dict]) -> None:
        """Rebuild today's simulated position after a restart."""
        for row in rows:
            if row["kind"] == "entry":
                self.trades += 1
                self.position = {"ts": row["ts"], "price": row["price"], "premium": row["premium"],
                                 "iopv": row["iopv"]}
            elif row["kind"] == "exit":
                self.position = None

    # -- inputs -----------------------------------------------------------------
    def _update(self, now: datetime, rows: Iterable[dict], ok_sources: Iterable[str] | None) -> None:
        for row in rows:
            symbol = row.get("symbol")
            if not symbol or row.get("price") is None:
                continue
            self.latest[symbol] = row
        # Live mode passes the sources that answered this cycle. Replay passes None:
        # stored rows only exist for successful fetches, so every source counts as fresh.
        for source in (("tencent", "naver") if ok_sources is None else ok_sources):
            self.source_seen[source] = now

    def _basket(self, weights: dict[str, float]) -> float | None:
        total = 0.0
        for symbol, weight in weights.items():
            price = (self.latest.get(symbol) or {}).get("price")
            if not price or price <= 0:
                return None
            total += weight * math.log(price)
        return total / sum(weights.values()) * 100

    def _ago(self, now: datetime, seconds: float, index: int) -> float | None:
        """Value of history column `index` at or just before now - seconds."""
        cutoff = now - timedelta(seconds=seconds)
        for ts, *values in reversed(self.history):
            if ts <= cutoff:
                return values[index]
        return None

    def _fresh(self, now: datetime) -> bool:
        limit = timedelta(seconds=self.config.stale_seconds)
        return all(now - self.source_seen.get(src, datetime.min.replace(tzinfo=now.tzinfo)) <= limit
                   for src in ("tencent", "naver"))

    # -- main entry point ---------------------------------------------------------
    def on_cycle(self, now: datetime, rows: Iterable[dict], ok_sources: Iterable[str] | None = None) -> list[Signal]:
        day = now.date().isoformat()
        if day != self.day:
            self._reset(day)
        self._update(now, rows, ok_sources)
        signals = self._evaluate(now)
        for signal in signals:
            if self.store is not None:
                self.store.record_signal(asdict(signal))
            if self.notify is not None:
                self.notify(signal)
        return signals

    def _evaluate(self, now: datetime) -> list[Signal]:
        etf = self.latest.get(TARGET) or {}
        bid, ask = etf.get("bid1") or 0, etf.get("ask1") or 0
        premium, iopv = etf.get("premium_pct"), etf.get("iopv")
        a_now, k_now = self._basket(A_WEIGHTS), self._basket(K_WEIGHTS)
        t = now.time()
        session = in_continuous_session(t)
        tradable = session and bid > 0 and ask > 0 and premium is not None

        self.history.append((now, a_now, k_now, premium if tradable else None))
        while self.history and self.history[0][0] < now - timedelta(minutes=35):
            self.history.popleft()
        if tradable:
            self.premium_low = premium if self.premium_low is None else min(self.premium_low, premium)
            self.premium_high = premium if self.premium_high is None else max(self.premium_high, premium)

        if session and not tradable and etf:
            if self.position and not self.halt_warned:
                self.halt_warned = True
                return [self._signal(now, "warn", "盘口为空（疑似停牌），模拟持仓暂时无法卖出", None, premium, iopv)]
            return []
        if not tradable:
            return []
        self.halt_warned = False

        a5, k5 = self._delta(a_now, self._ago(now, 300, 0)), self._delta(k_now, self._ago(now, 300, 1))
        a1 = self._delta(a_now, self._ago(now, 60, 0))
        p1 = self._delta(premium, self._ago(now, 60, 2))
        recent = [p for ts, _, _, p in self.history if p is not None and ts >= now - timedelta(minutes=30)]
        median30 = statistics.median(recent) if len(recent) >= 30 else None
        ctx = {"a5": a5, "k5": k5, "a1": a1, "p1": p1, "median30": median30, "bid": bid, "ask": ask,
               "premium_low": self.premium_low, "premium_high": self.premium_high}

        if self.position:
            return self._check_exit(now, bid, premium, iopv, ctx)
        return self._check_entry(now, ask, premium, iopv, ctx)

    @staticmethod
    def _delta(now_value, past_value):
        return None if now_value is None or past_value is None else now_value - past_value

    def _check_entry(self, now, ask, premium, iopv, ctx) -> list[Signal]:
        cfg, t = self.config, now.time()
        if self.trades >= cfg.max_trades_per_day or not (cfg.entry_start <= t < cfg.last_entry):
            return []
        if ctx["a5"] is None or ctx["k5"] is None or not self._fresh(now):
            return []
        if premium >= cfg.premium_cap or premium > self.premium_low + cfg.premium_from_low:
            return []
        if ctx["a5"] <= cfg.a_up_5m or ctx["k5"] <= cfg.k_up_5m:
            return []
        self.trades += 1
        self.position = {"ts": now.isoformat(), "price": ask, "premium": premium, "iopv": iopv}
        reason = (f"A股权重组合5分钟 {ctx['a5']:+.2f}%、韩股权重组合 {ctx['k5']:+.2f}%，"
                  f"溢价 {premium:.2f}% 距当日低点 {premium - self.premium_low:.2f} 个百分点")
        return [self._signal(now, "entry", reason, ask, premium, iopv, detail=ctx)]

    def _check_exit(self, now, bid, premium, iopv, ctx) -> list[Signal]:
        cfg, pos, t = self.config, self.position, now.time()
        ret = (bid / pos["price"] - 1) * 100
        gain = premium - pos["premium"]
        held = (now - datetime.fromisoformat(pos["ts"])).total_seconds()
        settled = held >= cfg.min_hold_seconds
        checks = [
            (ret <= cfg.stop_loss, f"止损：模拟收益 {ret:+.2f}%"),
            (t >= cfg.force_exit, f"到达 {cfg.force_exit.strftime('%H:%M')} 强制离场"),
            (settled and ctx["a1"] is not None and ctx["a1"] <= cfg.a_drop_1m,
             f"A股权重组合1分钟 {ctx['a1'] or 0:+.2f}%，持仓股转跌"),
            (settled and ctx["p1"] is not None and ctx["p1"] >= cfg.spike_1m,
             f"溢价1分钟内上升 {ctx['p1'] or 0:+.2f} 个百分点"),
            (settled and ctx["median30"] is not None and premium - ctx["median30"] >= cfg.spike_vs_median
             and gain >= cfg.spike_min_gain,
             f"溢价高于30分钟中位数 {premium - (ctx['median30'] or premium):.2f} 个百分点，较入场 {gain:+.2f}"),
            (settled and gain >= cfg.premium_gain, f"溢价较入场上升 {gain:+.2f} 个百分点"),
        ]
        reason = next((text for hit, text in checks if hit), None)
        if reason is None:
            return []
        detail = {**ctx, "entry_ts": pos["ts"], "entry_price": pos["price"], "entry_premium": pos["premium"],
                  "iopv_change": (iopv / pos["iopv"] - 1) * 100 if iopv and pos.get("iopv") else None,
                  "premium_change": gain}
        self.position = None
        return [self._signal(now, "exit", reason, bid, premium, iopv, ret_pct=ret, detail=detail)]

    def _signal(self, now, kind, reason, price, premium, iopv, ret_pct=None, detail=None) -> Signal:
        return Signal(day=self.day, ts=now.isoformat(), kind=kind, reason=reason, price=price,
                      premium=premium, iopv=iopv, ret_pct=ret_pct, detail=dict(detail or {}))


def format_signal(signal: Signal) -> str:
    """Feishu text for one simulated signal."""
    def n(value, spec=".3f"):
        return "--" if value is None else format(value, spec)

    title = {"entry": "模拟买入", "exit": "模拟卖出", "warn": "模拟提醒"}[signal.kind]
    lines = [f"【模拟信号】513310 {title}", f"时间：{signal.ts[11:19]}", f"原因：{signal.reason}"]
    d = signal.detail
    if signal.kind == "entry":
        lines += [f"模拟成交价（卖一）：{n(signal.price)}", f"溢价：{n(signal.premium, '.2f')}%  IOPV：{n(signal.iopv, '.4f')}",
                  f"当日溢价区间：{n(d.get('premium_low'), '.2f')}% ~ {n(d.get('premium_high'), '.2f')}%",
                  "计划：溢价急升 / 溢价+1个百分点 / 持仓股转跌（持有满3分钟后）/ 止损 -0.8% / 11:25 前离场"]
    elif signal.kind == "exit":
        lines += [f"模拟成交价（买一）：{n(signal.price)}  入场价：{n(d.get('entry_price'))}（{str(d.get('entry_ts'))[11:19]}）",
                  f"模拟收益：{n(signal.ret_pct, '+.2f')}%",
                  f"溢价变化：{n(d.get('premium_change'), '+.2f')} 个百分点  IOPV变化：{n(d.get('iopv_change'), '+.2f')}%"]
    else:
        lines.append(f"当前溢价：{n(signal.premium, '.2f')}%")
    lines.append("说明：模拟信号，用于验证策略，不构成交易建议。参数基于 4 个交易日选取，尚未经过样本外验证。")
    return "\n".join(lines)


class AsyncNotifier:
    """Send texts on a background thread so a slow lark-cli call never delays polling."""

    def __init__(self, sender, formatter: Callable[[Signal], str] = format_signal) -> None:
        self.sender = sender
        self.formatter = formatter
        self._queue: queue.Queue = queue.Queue()
        self._thread = threading.Thread(target=self._run, name="t0-signal-notifier", daemon=True)
        self._thread.start()

    def __call__(self, signal: Signal) -> None:
        self._queue.put(signal)

    def _run(self) -> None:
        while True:
            signal = self._queue.get()
            try:
                self.sender.send_text(self.formatter(signal), signal.event_id)
            except Exception:
                logger.exception("simulated signal notification failed: %s", signal.event_id)
            finally:
                self._queue.task_done()

    def flush(self, timeout: float = 30.0) -> None:
        deadline = datetime.now() + timedelta(seconds=timeout)
        while self._queue.unfinished_tasks and datetime.now() < deadline:
            threading.Event().wait(0.05)


def replay_day(db_path, day: str, config: SignalConfig | None = None) -> list[Signal]:
    """Feed one recorded day through the engine (no store, no notifications)."""
    import sqlite3

    nxt = (datetime.fromisoformat(day) + timedelta(days=1)).date().isoformat()
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as conn:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            "SELECT * FROM quotes WHERE observed_at >= ? AND observed_at < ? ORDER BY observed_at", (day, nxt))]
    engine = PaperSignalEngine(config)
    signals: list[Signal] = []
    batch: list[dict] = []
    current = None
    for row in rows + [{"observed_at": None}]:
        if row["observed_at"] != current:
            if batch:
                signals += engine.on_cycle(datetime.fromisoformat(current), batch)
            batch, current = [], row["observed_at"]
        if row["observed_at"] is not None:
            batch.append(row)
    return signals
