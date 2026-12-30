from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query

from agents.filings import Action, Chamber, PendingReport, Portfolio, TrackerOverview, TradePage, filings_store

router = APIRouter(prefix="/api/filings", tags=["filings"])


@router.get("")
def overview() -> TrackerOverview:
    return filings_store().overview()


@router.get("/managers/{cik}")
def manager_portfolio(
    cik: Annotated[str, Path(pattern=r"^[0-9]{10}$")],
    quarter: date | None = None,
    q: Annotated[str, Query(max_length=120)] = "",
    movement: Literal["all", "changes", "new", "increased", "reduced", "absent"] = "all",
    instrument: Literal["all", "shares", "options", "other"] = "all",
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Portfolio:
    portfolio = filings_store().portfolio(cik, quarter)
    if portfolio is None:
        raise HTTPException(404, "Für diesen Manager und Stichtag liegt keine Bestandstabelle vor.")
    query = q.strip().casefold()
    matches = []
    for position in portfolio.positions:
        if query not in f"{position.issuer} {position.cusip} {position.security_class}".casefold():
            continue
        category = "options" if position.option else "shares" if position.unit == "SH" else "other"
        if instrument not in ("all", category):
            continue
        if movement == "changes" and position.movement in ("unchanged", "unknown"):
            continue
        if movement not in ("all", "changes", position.movement):
            continue
        matches.append(position)
    return portfolio.model_copy(update={"positions": matches[offset:offset + limit], "total": len(matches)})


@router.get("/trades")
def trades(
    chamber: Chamber | None = None,
    action: Action | None = None,
    q: Annotated[str, Query(max_length=120)] = "",
    stocks_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TradePage:
    return filings_store().trade_page(chamber, action, q.strip(), limit, offset, stocks_only=stocks_only)


@router.get("/pending")
def pending_reports(
    chamber: Chamber | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[PendingReport]:
    return filings_store().pending_reports(chamber, limit, offset)
