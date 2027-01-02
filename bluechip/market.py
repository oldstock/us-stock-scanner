"""US equity session calendar, including observed holidays and short sessions."""

from datetime import datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo

import exchange_calendars as xc

ET = ZoneInfo("America/New_York")
PH = ZoneInfo("Asia/Manila")
UTC = timezone.utc
CAL = xc.get_calendar("XNYS", start="2000-01-01", end="2036-12-31")


def closing(day):
    return CAL.session_close(day).to_pydatetime()


def latest(now=None, delay=0):
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        raise ValueError("timestamp must have a time zone")
    today = now.astimezone(ET).date()
    session = CAL.date_to_session(today, direction="previous")
    if now < closing(session) + timedelta(minutes=delay):
        session = CAL.previous_session(session)
    return session.date().isoformat()


def due(now):
    day = latest(now, 15)
    if now > closing(day) + timedelta(hours=11):
        return None
    return day


@lru_cache(32)
def dates(day, n=252):
    i = CAL.sessions.get_loc(day)
    return CAL.sessions[i - n + 1 : i + 1].strftime("%Y-%m-%d").tolist()


def distance(day, target):
    if not target or target < day:
        return None
    return int(len(CAL.sessions_in_range(day, target)) - 1)
