from __future__ import annotations

import re
from datetime import UTC, date, datetime, time, timedelta
from hashlib import sha256
from html import escape
from math import isfinite
from zoneinfo import ZoneInfo

import httpx

from agents.catalog import DailyClose, Evidence, ReportChart
from agents.chart_style import ACCENT, INK, MUTED, PANEL, RULE, SVG_THEME, WASH
from agents.paths import report_charts_dir
from agents.storage import write_text

_US_ZONE = ZoneInfo("America/New_York")


def _history(client: httpx.Client, ticker: str, start: date, end: date) -> list[DailyClose]:
    params = {
        "period1": int(datetime.combine(start, time.min, _US_ZONE).timestamp()),
        "period2": int(datetime.combine(end + timedelta(days=1), time.min, _US_ZONE).timestamp()),
        "interval": "1d",
    }
    for host in ("query1.finance.yahoo.com", "query2.finance.yahoo.com"):
        try:
            response = client.get(f"https://{host}/v8/finance/chart/{ticker}", params=params)
            response.raise_for_status()
            data = response.json()["chart"]["result"][0]
            meta = data["meta"]
            if (meta["symbol"], meta["currency"], meta["instrumentType"], meta["dataGranularity"]) != (
                ticker, "USD", "EQUITY", "1d",
            ):
                continue
            closes = {}
            values = data["indicators"]["quote"][0]["close"]
            for timestamp, value in zip(data["timestamp"], values, strict=True):
                if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value) or value <= 0:
                    continue
                session = datetime.fromtimestamp(timestamp, UTC).astimezone(_US_ZONE).date()
                if start <= session <= end:
                    closes[session] = DailyClose(date=session, close=value)
            if closes:
                return [closes[session] for session in sorted(closes)]
        except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError, OverflowError, OSError):
            continue
    return []


def _window_svg(
    prices: list[DailyClose], title: str, caption: str, start: date, end: date, dates: list[date],
) -> str:
    first, last = prices[0].date, prices[-1].date
    lo, hi = min(row.close for row in prices), max(row.close for row in prices)
    if lo == hi:
        lo, hi = lo * 0.99, hi * 1.01

    def x(day: date) -> float:
        return 76 + (day - first).days * 610 / (last - first).days

    def y(price: float) -> float:
        return 240 - (price - lo) * 170 / (hi - lo)

    grid = []
    for price in (lo, (lo + hi) / 2, hi):
        grid.append(f'<path d="M76 {y(price):.1f}H686" stroke="{RULE}"/>')
        grid.append(f'<text class="chart-value" x="66" y="{y(price) + 5:.1f}" text-anchor="end" '
                    f'fill="{MUTED}">{price:.2f}</text>')
    marks = [f'<path d="M{x(mark):.1f} 62V242" stroke="{ACCENT}" stroke-dasharray="4 4"/>' for mark in dates]
    points = ' '.join(f"{x(row.date):.1f},{y(row.close):.1f}" for row in prices)
    window = f'<rect x="{x(start):.1f}" y="62" width="{x(end) - x(start):.1f}" height="180" fill="{WASH}"/>'
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 720 326" role="img" aria-label="{escape(caption)}">'
        f'<style>{SVG_THEME}</style><rect width="720" height="326" fill="{PANEL}"/>'
        f'<text x="24" y="34" font-size="21" font-weight="600" fill="{INK}">{escape(title)}</text>'
        f'<text x="24" y="54" font-size="13" fill="{MUTED}">Tagesschlusskurse in USD</text>'
        f'{window}{"".join(grid)}{"".join(marks)}<polyline points="{points}" fill="none" stroke="{ACCENT}" stroke-width="2.5"/>'
        f'<text x="76" y="264" fill="{MUTED}">{first:%d.%m.%Y}</text>'
        f'<text x="686" y="264" text-anchor="end" fill="{MUTED}">{last:%d.%m.%Y}</text>'
        f'<text x="24" y="298" font-size="13" fill="{MUTED}">{escape(caption)}</text></svg>'
    )


def filing_window_chart(
    day: str, filing_sources: list[Evidence], quotes: dict[str, Evidence],
) -> tuple[ReportChart, Evidence] | None:
    until = date.fromisoformat(day) - timedelta(days=1)
    attempted = set()
    for filing in filing_sources:
        if len(attempted) >= 2:
            break
        if not filing.instrument or not filing.data_as_of:
            continue
        is_13f = filing.excerpt.startswith("[13F-EINZEL]")
        if is_13f:
            ticker = next((ticker for ticker, quote in quotes.items()
                           if quote.instrument and quote.instrument.startswith("US")
                           and quote.instrument[2:-1] == filing.instrument), None)
        else:
            ticker = filing.instrument if filing.excerpt.startswith("[KONGRESS]") else None
        if not ticker or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,11}", ticker) or ticker not in quotes:
            continue
        quote = quotes[ticker]
        if not quote.instrument or not quote.instrument.startswith("US"):
            continue
        end = date.fromisoformat(filing.data_as_of)
        refs, dates = [filing.id], []
        if is_13f:
            start = end.replace(month=end.month - 2, day=1)
        else:
            related = [row for row in filing_sources if row.instrument == ticker and row.data_as_of
                       and row.excerpt.startswith("[KONGRESS]")]
            dates = sorted({date.fromisoformat(row.data_as_of) for row in related})
            refs, start, end = list(dict.fromkeys(row.id for row in related)), dates[0], dates[-1]
        if (ticker, start, end) in attempted or end > until or (end - start).days > 100:
            continue
        attempted.add((ticker, start, end))
        with httpx.Client(timeout=6, headers={"User-Agent": "Mozilla/5.0"}) as client:
            prices = _history(client, ticker, start - timedelta(days=18), min(until, end + timedelta(days=18)))
        if (len(prices) < 8 or prices[0].date > start or prices[-1].date < end
                or any((right.date - left.date).days > 7 for left, right in zip(prices, prices[1:]))):
            continue
        title = f"{ticker} im {'13F-Berichtsquartal' if is_13f else 'Zeitraum der Kongressgeschäfte'}"
        label = "Berichtsquartal" if is_13f else "Gemeldete Handelstage"
        window = f"{start:%d.%m.%Y} bis {end:%d.%m.%Y}" if start != end else f"{start:%d.%m.%Y}"
        caption = f"{label} {window} · Yahoo Finance"
        digest = sha256(repr((refs, prices)).encode()).hexdigest()[:20]
        filename = f"filing-window-{digest}.svg"
        write_text(report_charts_dir(day) / filename, _window_svg(prices, title, caption, start, end, dates))
        price_source = Evidence(
            id=f"filing-prices-{digest}", kind="quote", provider="Yahoo Finance", title=title,
            url=f"https://finance.yahoo.com/quote/{ticker}/history/",
            instrument=ticker, currency="USD", data_as_of=prices[-1].date.isoformat(),
            excerpt=f"{caption}. Kursdaten vom {prices[0].date:%d.%m.%Y} bis {prices[-1].date:%d.%m.%Y}.",
        )
        return ReportChart(
            title=title, caption=caption, description=f"{title}. Tagesschlusskurse in US-Dollar. {caption}.",
            url=f"/report-assets/{day}/assets/charts/{filename}", evidence_ids=[price_source.id] + refs,
        ), price_source
    return None
