from __future__ import annotations

import math
from datetime import datetime, timedelta

from agents.catalog import Evidence, ReportChart, ReportChartPoint
from agents.lsx_sessions import last_closed_lsx_session


def edition_quote_chart(quotes: list[Evidence], cutoff: datetime) -> ReportChart | None:
    latest = last_closed_lsx_session(cutoff)
    previous = last_closed_lsx_session(latest.opens - timedelta(microseconds=1))

    points = []
    for quote in quotes:
        if quote.kind != "quote" or quote.provider != "Trade Republic":
            continue
        closes = {point.date: point.close for point in quote.price_history}
        if previous.day not in closes or latest.day not in closes:
            continue
        change = 100 * (closes[latest.day] / closes[previous.day] - 1)
        if math.isfinite(change):
            points.append(ReportChartPoint(label=quote.title, change=change, evidence_id=quote.id))
    points.sort(key=lambda point: abs(point.change), reverse=True)
    if len(points) < 2 or abs(points[0].change) < 0.05:
        return None

    title = "Kursbewegungen der Fokusaktien"
    caption = (
        f"{previous.day:%d.%m.%Y} bis {latest.day:%d.%m.%Y} · LSX-Tagesschlusskurse in Prozent "
        "· Trade Republic"
    )
    values = ", ".join(
        f"{point.label} {format(point.change, '+.1f').replace('.', ',')} %" for point in points
    )
    return ReportChart(
        title=title, caption=caption, description=f"{title}. {values}. {caption}.",
        evidence_ids=[point.evidence_id for point in points], points=points,
    )


def quote_comparison_evidence(quotes: dict[str, Evidence], cutoff: datetime) -> dict[str, Evidence]:
    latest = last_closed_lsx_session(cutoff)
    previous = last_closed_lsx_session(latest.opens - timedelta(microseconds=1))
    enriched = quotes.copy()
    for ticker, quote in quotes.items():
        closes = {point.date: point.close for point in quote.price_history}
        if quote.provider != "Trade Republic" or latest.day not in closes or previous.day not in closes:
            continue
        change = 100 * (closes[latest.day] / closes[previous.day] - 1)
        if not math.isfinite(change):
            continue
        enriched[ticker] = quote.model_copy(update={
            "excerpt": (f"{quote.title}: Schlusskurs {closes[latest.day]:.2f} {quote.currency} am {latest.day:%d.%m.%Y}. "
                        f"{change:+.2f} % gegenüber {previous.day:%d.%m.%Y}. LSX-Tagesschlusskurse · Trade Republic."),
            "session_change_percent": change,
        })
    return enriched
