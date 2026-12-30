from __future__ import annotations

import json
import math
import os
import re
from time import monotonic
from datetime import UTC, date, datetime, timedelta
from typing import NamedTuple, TypeVar

import httpx
from dateutil.relativedelta import relativedelta
from websockets.exceptions import WebSocketException
from websockets.sync.client import ClientConnection, connect

from agents.catalog import DailyClose, Evidence, StockFocus, now
from agents.lsx_sessions import LSX_ZONE, last_closed_lsx_session
from agents.models import WatchlistStock

TRADE_REPUBLIC_URL = "https://support.traderepublic.com/de-de/841-Which-prices-do-I-see-in-the-app"
TRADE_REPUBLIC_SOCKET = "wss://api.traderepublic.com"
_TRADE_REPUBLIC_CONNECT = 'connect 31 {"locale":"de","platformId":"webtrading","clientId":"app.traderepublic.com","platformVersion":"Financial News","clientVersion":"1.0.0"}'
_MAX_QUOTE_SYMBOLS = 50
_HISTORY_TOPIC = "aggregateHistoryLight"
_DAILY_MS = 86_400_000
CIQ_BASE = "https://api-ciq.marketintelligence.spglobal.com/gdsapi/rest"
CIQ_GUIDE = "https://www.support.marketplace.spglobal.com/en/delivery-resources#sec3.S&P-Capital-IQ-API"
_ISIN = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")
_SubscriptionKey = TypeVar("_SubscriptionKey")


class SourceResult(NamedTuple):
    evidence: list[Evidence]
    message: str
    incomplete: bool = False


def _quote_side(value: dict) -> tuple[float, datetime]:
    raw_price, millis = value["price"], value["time"]
    if isinstance(raw_price, bool) or not isinstance(millis, int) or millis <= 0:
        raise ValueError("Ungültiges Kursformat")
    amount = float(raw_price)
    if not math.isfinite(amount) or amount <= 0:
        raise ValueError("Ungültiger Kurs")
    return amount, datetime.fromtimestamp(millis / 1000, UTC)


def _completed_daily_closes(history: dict, observed_at: datetime) -> list[DailyClose]:
    points = history.get("aggregates")
    if history.get("resolution") != _DAILY_MS or not isinstance(points, list):
        return []

    session = last_closed_lsx_session(observed_at)
    start_day = observed_at.astimezone(LSX_ZONE).date() - relativedelta(months=1)
    closes = {}
    for point in points:
        try:
            close, timestamp = _quote_side({"price": point["close"], "time": point["time"]})
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            continue
        day = timestamp.astimezone(LSX_ZONE).date()
        if start_day <= day <= session.day:
            closes[day] = close
    return [DailyClose(date=day, close=closes[day]) for day in sorted(closes)]


def parse_trade_republic_quote(
    ticker: dict, instrument: dict, isin: str, observed_at: datetime, *, name: str = "",
    history: dict | None = None,
) -> Evidence:
    if instrument.get("isin") != isin:
        raise ValueError("Falsche ISIN")
    listing = next((item for item in instrument["listings"]
                    if isinstance(item, dict) and item.get("slug") == "LSX" and item.get("active")), None)
    currency = listing.get("currencyId") if listing else None
    if not isinstance(currency, str) or not re.fullmatch(r"[A-Z]{3}", currency):
        raise ValueError("Handelswährung fehlt")
    bid, bid_at = _quote_side(ticker["bid"])
    ask, ask_at = _quote_side(ticker["ask"])
    if bid > ask:
        raise ValueError("Inkonsistente Geld- und Briefkurse")
    title = name or instrument.get("name") or isin
    mid = bid + (ask - bid) / 2
    as_of = min(bid_at, ask_at)
    return Evidence(
        id=f"tr-{isin}", kind="quote", provider="Trade Republic",
        title=title, url=TRADE_REPUBLIC_URL, instrument=isin, currency=currency,
        venue="Lang & Schwarz Exchange (LSX)", source_endpoint=TRADE_REPUBLIC_SOCKET,
        observed_at=observed_at, data_as_of=as_of.isoformat(),
        price_history=_completed_daily_closes(history or {}, observed_at),
        bid=bid, ask=ask, mid=mid, bid_at=bid_at, ask_at=ask_at,
        excerpt=f"Geld {bid} {currency} · Brief {ask} {currency}",
    )


def _receive_public_quotes(
    socket: ClientConnection, symbols: list[str],
) -> dict[tuple[str, str], dict]:
    requests = {}
    for isin in symbols:
        for topic in ("ticker", "instrument", _HISTORY_TOPIC):
            payload = {"type": topic, "id": isin if topic == "instrument" else f"{isin}.LSX"}
            if topic == _HISTORY_TOPIC:
                payload.update(range="1m", resolution=_DAILY_MS)
            requests[(isin, topic)] = payload
    return _public_subscriptions(socket, requests)


def _public_subscriptions(
    socket: ClientConnection, requests: dict[_SubscriptionKey, dict], *, first_id: int = 1,
) -> dict[_SubscriptionKey, dict]:
    pending = {}
    for index, (key, payload) in enumerate(requests.items(), first_id):
        sub_id = str(index)
        pending[sub_id] = key
        socket.send(f"sub {sub_id} {json.dumps(payload)}")
    responses = {}
    until = monotonic() + 10
    while pending and (remaining := until - monotonic()) > 0:
        try:
            message = socket.recv(timeout=remaining)
        except (TimeoutError, WebSocketException):
            break
        if not isinstance(message, str):
            continue
        subscription, _, body = message.partition(" ")
        code, _, payload = body.partition(" ")
        if subscription not in pending or code not in ("A", "E", "C"):
            continue
        request = pending.pop(subscription)
        if code != "A":
            continue
        try:
            decoded = json.loads(payload)
        except ValueError:
            continue
        if isinstance(decoded, dict):
            responses[request] = decoded
    return responses


def _matches_ticker(instrument: dict, ticker: str) -> bool:
    if instrument.get("typeId") != "stock":
        return False
    if instrument.get("homeSymbol") == ticker:
        return True
    return any(
        isinstance(listing, dict) and listing.get("active") and listing.get("symbolAtExchange") == ticker
        for listing in instrument.get("listings") or []
    )


def trade_republic_focus_quotes(
    stocks: list[StockFocus], watchlist: list[WatchlistStock],
) -> dict[str, Evidence]:
    if not stocks:
        return {}
    configured = {
        stock.ticker.strip().upper(): stock.isin.strip().upper()
        for stock in watchlist if _ISIN.fullmatch(stock.isin.strip().upper())
    }
    searches = {
        stock.ticker: {"type": "neonSearch", "data": {
            "q": stock.ticker, "filter": [{"key": "type", "value": "stock"}], "page": 1, "pageSize": 6,
        }}
        for stock in stocks if stock.ticker not in configured
    }
    try:
        with connect(TRADE_REPUBLIC_SOCKET, open_timeout=8, close_timeout=2, max_size=262144) as socket:
            socket.send(_TRADE_REPUBLIC_CONNECT)
            if socket.recv(timeout=8) != "connected":
                return {}
            found = _public_subscriptions(socket, searches, first_id=1000)
            candidates = {}
            for stock in stocks:
                ticker = stock.ticker
                if ticker in configured:
                    candidates[ticker] = [configured[ticker]]
                    continue
                candidates[ticker] = [
                    item["isin"] for item in found.get(ticker, {}).get("results", [])
                    if isinstance(item, dict) and item.get("instrumentType") == "stock"
                    and _ISIN.fullmatch(str(item.get("isin", "")))
                ]
            symbols = list(dict.fromkeys(isin for matches in candidates.values() for isin in matches))
            fields = _receive_public_quotes(socket, symbols)
    except (OSError, WebSocketException):
        return {}

    quotes = {}
    observed_at = now()
    for stock in stocks:
        valid = []
        for isin in dict.fromkeys(candidates[stock.ticker]):
            instrument = fields.get((isin, "instrument"), {})
            if not _matches_ticker(instrument, stock.ticker):
                continue
            try:
                quote = parse_trade_republic_quote(
                    fields[(isin, "ticker")], instrument, isin, observed_at,
                    name=stock.name, history=fields.get((isin, _HISTORY_TOPIC)),
                )
            except (KeyError, TypeError, ValueError, OverflowError, OSError):
                continue
            valid.append((quote, str(instrument.get("shortName", "")).casefold()))
        if len(valid) > 1:
            valid = [match for match in valid if match[1] == stock.name.casefold()]
        if len(valid) == 1:
            quotes[stock.ticker] = valid[0][0]
    return quotes


def trade_republic_quotes(stocks: list[WatchlistStock]) -> SourceResult:
    names = {stock.isin.strip().upper(): stock.name.strip() for stock in stocks if stock.isin.strip()}
    if not names:
        return SourceResult([], "Für Trade-Republic-Kurse ist keine Watchlist-ISIN eingetragen.")
    symbols = [isin for isin in names if _ISIN.fullmatch(isin)][:_MAX_QUOTE_SYMBOLS]
    fields = {}
    if symbols:
        try:
            with connect(
                TRADE_REPUBLIC_SOCKET, open_timeout=8, close_timeout=2, max_size=262144,
            ) as socket:
                socket.send(_TRADE_REPUBLIC_CONNECT)
                if socket.recv(timeout=8) != "connected":
                    return SourceResult([], "Der öffentliche Trade-Republic-Kursfeed hat die Verbindung abgelehnt.", True)
                fields = _receive_public_quotes(socket, symbols)
        except (OSError, WebSocketException):
            return SourceResult([], "Der öffentliche Trade-Republic-Kursfeed war nicht erreichbar.", True)

    result = []
    missing = []
    observed_at = now()
    for isin, name in names.items():
        try:
            result.append(parse_trade_republic_quote(
                fields[(isin, "ticker")], fields[(isin, "instrument")], isin, observed_at,
                name=name, history=fields.get((isin, _HISTORY_TOPIC)),
            ))
        except (KeyError, TypeError, ValueError, OverflowError, OSError):
            missing.append(isin)
    with_history = sum(len(item.price_history) >= 2 for item in result)
    message = f"{len(result)} von {len(names)} Kursbelegen über Trade Republic · LSX abgerufen."
    if result:
        message += f" Für {with_history} von {len(result)} Werten liegen Monatsverläufe vor."
    if missing:
        message += " Ohne Kursbeleg: " + ", ".join(missing) + "."
    return SourceResult(result, message, bool(missing))


def capital_iq_configured() -> bool:
    return bool(
        os.getenv("FINNEWS_CIQ_ACCESS_TOKEN")
        or (os.getenv("FINNEWS_CIQ_API_USERNAME") and os.getenv("FINNEWS_CIQ_API_PASSWORD"))
    )


def _ciq_token(client: httpx.Client) -> str:
    token = os.getenv("FINNEWS_CIQ_ACCESS_TOKEN")
    if token:
        return token
    response = client.post(
        f"{CIQ_BASE}/authenticate/api/v1/token",
        data={
            "username": os.environ["FINNEWS_CIQ_API_USERNAME"],
            "password": os.environ["FINNEWS_CIQ_API_PASSWORD"],
        },
    )
    response.raise_for_status()
    return response.json()["access_token"]


def _ciq_value(record: dict, cutoff: date) -> tuple[str, str, str] | None:
    headers = [re.sub(r"[^A-Z]", "", str(key).upper()) for key in record.get("Headers", [])]
    candidates = []
    for row in record.get("Rows", []):
        values = dict(zip(headers, row.get("Row", [])))
        amount = values.get("IQTOTALREV")
        raw_date = next((values[key] for key in (
            "FISCALPERIODENDDATE", "PERIODENDDATE", "PRICEDATED", "DATE", "ASOFDATE",
        ) if values.get(key)), None)
        unit = values.get("UNIT") or values.get("UNITS")
        if amount is None or not raw_date or not unit:
            continue
        for pattern in ("%Y-%m-%d", "%m/%d/%Y"):
            try:
                period = datetime.strptime(str(raw_date), pattern).date()
                numeric = float(amount)
            except (ValueError, TypeError):
                continue
            if period <= cutoff and math.isfinite(numeric):
                candidates.append((period.isoformat(), str(amount), str(unit)))
            break
    return max(candidates, default=None)


def capital_iq_fundamentals(stocks: list[WatchlistStock], cutoff: date) -> SourceResult:
    if not capital_iq_configured():
        return SourceResult([], "Für Capital IQ sind keine lizenzierten API-Zugangsdaten konfiguriert.", bool(stocks))
    identifiers = {stock.capital_iq_id.strip(): stock for stock in stocks if stock.capital_iq_id.strip()}
    if not identifiers:
        return SourceResult([], "Für Capital IQ fehlt ein Unternehmens- oder Börsenkürzel in der Watchlist.", True)
    requested = [{
        "function": "GDSHE", "identifier": identifier, "mnemonic": "IQ_TOTAL_REV",
        "properties": {
            "PeriodType": "IQ_FY", "currencyId": "USD",
            "startDate": (cutoff - timedelta(days=730)).strftime("%m/%d/%Y"),
            "endDate": cutoff.strftime("%m/%d/%Y"),
        },
    } for identifier in identifiers]
    try:
        with httpx.Client(timeout=20.0, follow_redirects=False) as client:
            token = _ciq_token(client)
            response = client.post(
                f"{CIQ_BASE}/v3/clientservice.json",
                json={"inputRequests": requested},
                headers={"Authorization": f"Bearer {token}"},
            )
            response.raise_for_status()
            records = response.json()["GDSSDKResponse"]
    except httpx.HTTPStatusError as exc:
        return SourceResult([], f"Capital IQ antwortete mit HTTP {exc.response.status_code}.", True)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return SourceResult([], "Die Capital-IQ-API lieferte keine auswertbare Antwort.", True)
    result = []
    problems = []
    for identifier, record in zip(identifiers, records):
        if not isinstance(record, dict) or record.get("ErrMsg"):
            problems.append(identifier)
            continue
        value = _ciq_value(record, cutoff)
        if value is None:
            problems.append(identifier)
            continue
        period, amount, unit = value
        name = identifiers[identifier].name or identifier
        result.append(Evidence(
            id=f"ciq-{len(result)+1}", kind="fundamental", provider="S&P Capital IQ",
            title=f"{name} · Jahresumsatz", url=CIQ_GUIDE, instrument=identifier,
            currency="USD", data_as_of=period, observed_at=now(),
            excerpt=f"Jahresumsatz {amount} {unit} · IQ_TOTAL_REV",
        ))
    incomplete = len(result) != len(identifiers)
    message = f"Capital IQ lieferte {len(result)} ausweisbare Umsatzbelege."
    if incomplete:
        message += " Für weitere Titel fehlten Wert, Einheit, Stichtag oder Berechtigung."
    return SourceResult(result, message, incomplete)
