"""Polling loop that records 513310 and its candidate factors.

Only rows whose values changed since the last write are stored, so idle
sources (closed markets, overnight US data) add nothing to the database.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone
from typing import Any, Callable

from .sources import ROW_FIELDS, QuoteSources
from .store import FactorStore

logger = logging.getLogger(__name__)

CN_TZ = timezone(timedelta(hours=8))

# Default factor universe. Symbols use each source's own naming.
# Holdings below are the fund's top 10 as of the 2026-09-30 quarterly report.
DEFAULT_TENCENT = (
    "sh513310", "sh512480", "sh588200",                       # target ETF, A-share semis, STAR chips
    "sh688256", "sz002371", "sh688012", "sh603986",            # 寒武纪, 北方华创, 中微公司, 兆易创新
    "sh688008", "sh688981", "sh688041",                        # 澜起科技, 中芯国际, 海光信息
    "sh512800",                                                # bank ETF: intraday seesaw with tech
)
DEFAULT_NAVER = ("005930", "000660", "036930")               # Samsung, SK hynix, Jusung Engineering
DEFAULT_SINA = ("b_KOSPI", "fx_susdkrw", "fx_susdcnh", "hf_NQ", "gb_$sox")


@dataclass
class RecorderConfig:
    fund_code: str = "513310"
    interval_seconds: float = 10.0
    # Beijing time. Korea trades 08:00-14:30, the ETF 09:15-15:00.
    window_start: dtime = dtime(8, 0)
    window_end: dtime = dtime(15, 5)
    holidays: set[date] = field(default_factory=set)
    max_backoff_seconds: float = 300.0


class FactorRecorder:
    def __init__(self, sources: QuoteSources, store: FactorStore, config: RecorderConfig | None = None,
                 clock: Callable[[], datetime] | None = None,
                 on_cycle: Callable[[datetime, list[dict], list[str]], Any] | None = None) -> None:
        self.sources = sources
        self.store = store
        self.config = config or RecorderConfig()
        self.clock = clock or (lambda: datetime.now(CN_TZ))
        # Optional hook (e.g. the paper signal engine) called after every cycle with
        # all rows fetched in that cycle and the sources that answered.
        self.on_cycle = on_cycle
        self._last: dict[str, tuple] = {}
        self._failures: dict[str, int] = {}
        self._retry_at: dict[str, float] = {}
        self._nav_date: date | None = None

    # -- schedule ---------------------------------------------------------
    def in_window(self, now: datetime) -> bool:
        if now.weekday() >= 5 or now.date() in self.config.holidays:
            return False
        return self.config.window_start <= now.time() <= self.config.window_end

    def seconds_until_window(self, now: datetime) -> float:
        candidate = now
        for _ in range(15):
            start = datetime.combine(candidate.date(), self.config.window_start, tzinfo=now.tzinfo)
            if start > now and self.in_window(start):
                return (start - now).total_seconds()
            candidate = datetime.combine(candidate.date() + timedelta(days=1), dtime(0, 0), tzinfo=now.tzinfo)
        return 3600.0

    # -- incremental write --------------------------------------------------
    # source_time is excluded: some sources (Naver) stamp every response with
    # server time, which would defeat de-duplication of unchanged quotes.
    _CHANGE_FIELDS = tuple(name for name in ROW_FIELDS if name != "source_time")

    def changed_rows(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        fresh = []
        for row in rows:
            key = tuple(row.get(name) for name in self._CHANGE_FIELDS)
            if self._last.get(row["symbol"]) != key:
                self._last[row["symbol"]] = key
                fresh.append(row)
        return fresh

    # -- one polling cycle -------------------------------------------------
    def poll_once(self) -> dict[str, int]:
        now = self.clock()
        observed_at = now.isoformat()
        stats = {"fetched": 0, "written": 0, "errors": 0}
        cycle_rows: list[dict] = []
        ok_sources: list[str] = []
        for source in self.sources.names():
            if time.monotonic() < self._retry_at.get(source, 0.0):
                continue
            try:
                rows = self.sources.fetch(source)
            except Exception as exc:  # network / parse errors must not stop recording
                failures = self._failures.get(source, 0) + 1
                self._failures[source] = failures
                delay = min(self.config.max_backoff_seconds, self.config.interval_seconds * 2 ** failures)
                self._retry_at[source] = time.monotonic() + delay
                stats["errors"] += 1
                logger.warning("source %s failed (%s); retry in %.0fs", source, exc, delay)
                continue
            self._failures[source] = 0
            stats["fetched"] += len(rows)
            stats["written"] += self.store.append(observed_at, self.changed_rows(rows))
            cycle_rows.extend(rows)
            ok_sources.append(source)
        self._refresh_nav(now)
        if self.on_cycle is not None:
            try:
                self.on_cycle(now, cycle_rows, ok_sources)
            except Exception:  # a strategy bug must never stop data recording
                logger.exception("on_cycle hook failed")
        return stats

    def _refresh_nav(self, now: datetime) -> None:
        # Published NAV changes once per day; refresh at most once per date.
        if self._nav_date == now.date():
            return
        try:
            rows = self.sources.fetch_nav_history(self.config.fund_code)
            self.store.upsert_nav(self.config.fund_code, rows)
            self._nav_date = now.date()
        except Exception as exc:
            logger.warning("NAV history refresh failed: %s", exc)

    def run_forever(self) -> None:
        while True:
            now = self.clock()
            if not self.in_window(now):
                wait = self.seconds_until_window(now)
                logger.info("outside recording window; sleeping %.0fs", min(wait, 1800))
                time.sleep(min(wait, 1800))
                continue
            started = time.monotonic()
            stats = self.poll_once()
            logger.info("cycle fetched=%(fetched)d written=%(written)d errors=%(errors)d", stats)
            time.sleep(max(1.0, self.config.interval_seconds - (time.monotonic() - started)))
