from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
DELIVERY_WINDOW = timedelta(minutes=20)


def morning_start(day: str) -> datetime:
    return datetime.combine(date.fromisoformat(day), time(hour=5), BERLIN)


def morning_target(day: str) -> str:
    return f"{day}@morning"
