from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import NamedTuple
from zoneinfo import ZoneInfo

from dateutil.easter import easter

LSX_ZONE = ZoneInfo("Europe/Berlin")
# Regular hours and the shortened final session published by Börse Hamburg.
_REGULAR_OPEN = time(7, 30)
_REGULAR_CLOSE = time(23)
_CLOSED_DATES = {(1, 1), (5, 1), (12, 24), (12, 25), (12, 26), (12, 31)}
_SHORT_SESSIONS = {date(2026, 12, 30): time(14)}


class TradeSession(NamedTuple):
    day: date
    opens: datetime
    closes: datetime


def last_lsx_session(cutoff: datetime) -> TradeSession:
    local = cutoff.astimezone(LSX_ZONE)
    day = local.date()
    while True:
        easter_sunday = easter(day.year)
        if day.weekday() < 5 and (day.month, day.day) not in _CLOSED_DATES and day not in (
            easter_sunday - timedelta(days=2), easter_sunday + timedelta(days=1),
        ):
            opens = datetime.combine(day, _REGULAR_OPEN, LSX_ZONE)
            if opens <= local:
                closes = datetime.combine(day, _SHORT_SESSIONS.get(day, _REGULAR_CLOSE), LSX_ZONE)
                return TradeSession(day, opens, closes)
        day -= timedelta(days=1)


def last_closed_lsx_session(cutoff: datetime) -> TradeSession:
    session = last_lsx_session(cutoff)
    if cutoff >= session.closes:
        return session
    return last_lsx_session(session.opens - timedelta(microseconds=1))
