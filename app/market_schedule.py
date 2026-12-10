from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from enum import Enum
from zoneinfo import ZoneInfo


class MarketSession(str, Enum):
    CLOSED = "closed"
    PRE_OPEN_AUCTION = "pre_open_auction"
    MORNING = "morning"
    MIDDAY_BREAK = "midday_break"
    AFTERNOON = "afternoon"
    CLOSING_AUCTION = "closing_auction"
    POST_CLOSE = "post_close"


@dataclass(frozen=True)
class SessionState:
    session: MarketSession
    now: datetime
    next_open: datetime | None = None
    next_close: datetime | None = None

    @property
    def is_request_window(self) -> bool:
        return self.session not in {MarketSession.CLOSED, MarketSession.MIDDAY_BREAK}


class AShareMarketSchedule:
    """Trading-session clock for the mainland A-share market.

    This intentionally models request windows rather than order execution. The
    pre-open and closing auctions are included because their indicative prices
    and volume are useful sentiment inputs. Holiday dates can be supplied as
    ``YYYY-MM-DD`` strings; without an exchange calendar dependency weekdays
    remain the conservative default.
    """

    timezone = ZoneInfo("Asia/Shanghai")
    _windows = (
        (time(9, 15), time(9, 25), MarketSession.PRE_OPEN_AUCTION),
        (time(9, 30), time(11, 30), MarketSession.MORNING),
        (time(13, 0), time(14, 57), MarketSession.AFTERNOON),
        (time(14, 57), time(15, 0), MarketSession.CLOSING_AUCTION),
        # Post-close fixed-price trading is relevant to ChiNext/STAR. It is
        # harmless for the default universe and keeps the schedule extensible.
        (time(15, 0), time(15, 5), MarketSession.POST_CLOSE),
    )

    def __init__(self, holidays: set[date] | None = None, timezone: ZoneInfo | None = None) -> None:
        self.holidays = set(holidays or ())
        self.timezone = timezone or self.timezone

    def localize(self, value: datetime | None = None) -> datetime:
        value = value or datetime.now(self.timezone)
        if value.tzinfo is None:
            return value.replace(tzinfo=self.timezone)
        return value.astimezone(self.timezone)

    def is_trading_day(self, value: date | datetime) -> bool:
        day = value.date() if isinstance(value, datetime) else value
        return day.weekday() < 5 and day not in self.holidays

    def state_at(self, value: datetime | None = None) -> SessionState:
        now = self.localize(value)
        if not self.is_trading_day(now):
            return SessionState(MarketSession.CLOSED, now, self._next_open(now), None)
        current = now.time()
        for start, end, session in self._windows:
            if start <= current < end:
                return SessionState(
                    session,
                    now,
                    self._at(now.date(), start),
                    self._at(now.date(), end),
                )
        next_open = self._next_open(now)
        # The lunch break is useful to distinguish from overnight/weekend.
        if time(11, 30) <= current < time(13, 0):
            return SessionState(MarketSession.MIDDAY_BREAK, now, next_open, None)
        return SessionState(MarketSession.CLOSED, now, next_open, None)

    def seconds_until_next_request(self, value: datetime | None = None, minimum: int = 5) -> int:
        state = self.state_at(value)
        if state.is_request_window:
            return 0
        target = state.next_open
        if target is None:
            target = self._next_open(state.now)
        return max(minimum, int((target - state.now).total_seconds()))

    def _at(self, day: date, clock: time) -> datetime:
        return datetime.combine(day, clock, tzinfo=self.timezone)

    def _next_open(self, now: datetime) -> datetime:
        cursor = now.date()
        for _ in range(8):
            if self.is_trading_day(cursor):
                for start, _, _session in self._windows:
                    candidate = self._at(cursor, start)
                    if candidate > now:
                        return candidate
            cursor += timedelta(days=1)
        raise RuntimeError("unable to find next A-share trading session")
