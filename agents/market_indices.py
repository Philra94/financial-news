from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, time, timedelta
from math import isfinite
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

from agents.catalog import DailyClose, Evidence, now
from agents.market_sources import SourceResult

INDICES = (
    ("^GSPC", "S&P 500", "USA", "America/New_York"),
    ("^NDX", "Nasdaq 100", "Nasdaq", "America/New_York"),
    ("^GDAXI", "DAX", "Xetra", "Europe/Berlin"),
)
_HOSTS = ("query1.finance.yahoo.com", "query2.finance.yahoo.com")


def _read_closes(payload: dict, symbol: str, day: date, zone: ZoneInfo) -> list[DailyClose]:
    result = payload["chart"]["result"][0]
    metadata = result["meta"]
    if metadata["symbol"] != symbol or metadata["instrumentType"] != "INDEX":
        return []
    if metadata["dataGranularity"] != "1d":
        return []

    closes = {}
    prices = result["indicators"]["quote"][0]["close"]
    for timestamp, price in zip(result["timestamp"], prices, strict=True):
        if isinstance(price, bool) or not isinstance(price, (int, float)) or not isfinite(price) or price <= 0:
            continue
        session = datetime.fromtimestamp(timestamp, UTC).astimezone(zone).date()
        if session < day:
            closes[session] = round(price, 2)

    recent = sorted(closes)[-2:]
    if len(recent) < 2 or (day - recent[-1]).days > 7 or (recent[-1] - recent[0]).days > 7:
        return []
    return [DailyClose(date=session, close=closes[session]) for session in recent]


def _market_index(
    client: httpx.Client, day: date, symbol: str, name: str, venue: str, tz: str,
) -> Evidence | None:
    zone = ZoneInfo(tz)
    params = {
        "period1": int(datetime.combine(day - timedelta(days=14), time.min, zone).timestamp()),
        "period2": int(datetime.combine(day, time.min, zone).timestamp()),
        "interval": "1d",
    }
    encoded_symbol = quote(symbol, safe="")
    for host in _HOSTS:
        url = f"https://{host}/v8/finance/chart/{encoded_symbol}"
        try:
            response = client.get(url, params=params)
            response.raise_for_status()
            closes = _read_closes(response.json(), symbol, day, zone)
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError, OSError, OverflowError):
            continue
        if closes:
            previous, latest = closes
            change = round(100 * (latest.close / previous.close - 1), 2)
            excerpt = (
                f"{name}: {latest.close:.2f} Punkte am {latest.date:%d.%m.%Y}, "
                f"{previous.close:.2f} Punkte am {previous.date:%d.%m.%Y}. "
                f"Tagesveränderung {change:+.2f} % vom vorherigen Börsenschluss."
            )
            return Evidence(
                id=f"index-{symbol[1:]}-{latest.date}", kind="index", provider="Yahoo Finance",
                title=name, url=f"https://finance.yahoo.com/quote/{encoded_symbol}/history/",
                excerpt=excerpt, observed_at=now(), data_as_of=latest.date.isoformat(),
                instrument=symbol, venue=venue, source_endpoint=str(response.url),
                price_history=closes, session_change_percent=change,
            )
    return None


def collect_market_indices(day: date) -> SourceResult:
    with httpx.Client(timeout=6, headers={"User-Agent": "Mozilla/5.0"}) as client:
        with ThreadPoolExecutor(max_workers=len(INDICES)) as pool:
            futures = [pool.submit(_market_index, client, day, *index) for index in INDICES]
            results = [future.result() for future in futures]
    evidence = [index for index in results if index is not None]
    missing = [entry[1] for entry, result in zip(INDICES, results) if result is None]
    message = f"{len(evidence)} von {len(INDICES)} Indizes mit zwei abgeschlossenen Handelssitzungen."
    if missing:
        message += " Ohne Kursbeleg: " + ", ".join(missing) + "."
    return SourceResult(evidence, message, bool(missing))
