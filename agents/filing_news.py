from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from hashlib import sha256

from agents.catalog import Evidence, ReportItem
from agents.filings import FilingsStore, Holding, Trade, complete_public_table, effective_filings

_PROVIDER = {"house": "House Clerk", "senate": "Senate eFD"}
_STOCK_TYPES = {"st", "stock", "common stock"}


def _number(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def _id(value: str) -> str:
    return f"filing-{sha256(value.encode()).hexdigest()[:24]}"


def _fund_comparisons(
    store: FilingsStore, cutoff: str, signals: dict[tuple[date, date], dict[str, Holding]],
) -> list[Evidence]:
    result = []
    for (period, previous), positions in signals.items():
        samples: dict[str, list[tuple[int, int]]] = {key: [] for key in positions}
        portfolios = store.quarter_filings(period, previous, cutoff)
        eligible = 0
        for quarters in portfolios.values():
            current, prior = (effective_filings(quarters.get(day, [])) for day in (period, previous))
            if (not complete_public_table(current) or not complete_public_table(prior)
                    or any(filing.combination for filing in current + prior)):
                continue
            eligible += 1
            counts = []
            for active in (prior, current):
                quantities = dict.fromkeys(positions, 0)
                conflicts = set()
                for filing in active:
                    for holding in filing.positions:
                        if holding.unit != "SH" or holding.option:
                            continue
                        for key, target in positions.items():
                            if holding.cusip == key:
                                quantities[key] += holding.quantity
                            elif holding.issuer.casefold() == target.issuer.casefold():
                                conflicts.add(key)
                counts.append((quantities, conflicts))
            (before, before_conflicts), (after, after_conflicts) = counts
            for key in positions:
                if ((key in before_conflicts and not before[key]) or (key in after_conflicts and not after[key])):
                    continue
                samples[key].append((before[key], after[key] - before[key]))
        for key, target in positions.items():
            sample = samples[key]
            increases = [change for _, change in sample if change > 0]
            reductions = [-change for _, change in sample if change < 0]
            before = sum(quantity for quantity, _ in sample)
            if len(increases) + len(reductions) < 2 or not before:
                continue
            net = sum(increases) - sum(reductions)
            relative = f"{net / before:+.1%}".replace(".", ",").replace("%", " %")
            largest = max((change for _, change in sample), key=abs)
            concentration = f"Ohne den größten absoluten Einzelbeitrag beträgt der Saldo {net - largest:+,} Stück."
            result.append(Evidence(
                id=_id(f"gross:{period}:{key}"), kind="filing", provider="SEC EDGAR · Financial News",
                title=f"{target.issuer} · 13F im Fondsvergleich", instrument=key, data_as_of=period.isoformat(),
                url="https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets",
                excerpt=(f"[13F-VERGLEICH] {target.issuer}, Klasse {target.security_class}, CUSIP {key}. "
                         f"Vergleich {previous:%d.%m.%Y} bis {period:%d.%m.%Y}. "
                         f"{len(sample)} Melder mit vergleichbaren amtlichen Tabellen je Aktienklasse, "
                         f"von {eligible} Meldern mit zwei öffentlichen Bestandsmeldungen, ohne Kombinationsmeldungen. "
                         f"{len(increases)} höhere Bestände, {len(reductions)} niedrigere Bestände. "
                         f"Bruttoaufbau {_number(sum(increases))}, Bruttoabbau {_number(sum(reductions))}, "
                         f"Nettosaldo {'+' if net > 0 else ''}{_number(net)} Stück ({relative}). "
                         f"{concentration.replace(',', '.')} Gemeldete Stückzahlen. Kapitalmaßnahmen separat prüfen."),
            ))
    return result


def _congress_item(trade: Trade) -> tuple[ReportItem, list[Evidence]]:
    ownership = "laut Meldung selbst" if trade.owner in ("Selbst", "Self") else trade.owner
    ticker = f" ({trade.ticker})" if trade.ticker else ""
    action = "Kauf" if trade.action == "purchase" else "Verkauf"
    text = (
        f"{trade.person} meldet einen {action} von {trade.asset}{ticker} "
        f"am {trade.traded:%d.%m.%Y} über {trade.amount}. Eingereicht am {trade.filed:%d.%m.%Y}. "
        f"Eigentümerrolle {ownership}."
    )
    evidence = Evidence(
        id=_id(f"{trade.url}:{trade.line}"), kind="filing", provider=_PROVIDER[trade.chamber],
        title=f"{trade.person} · Transaktionsmeldung", url=trade.url, excerpt=f"[KONGRESS] {text}",
        instrument=trade.ticker, data_as_of=trade.traded.isoformat(),
    )
    return ReportItem(kind="assessment", text=text, evidence_ids=[evidence.id]), [evidence]


def _shared_house_buys(
    store: FilingsStore, cutoff: datetime, new_purchases: list[Trade],
) -> list[tuple[ReportItem, list[Evidence]]]:
    tickers = {trade.ticker for trade in new_purchases if trade.chamber == "house" and trade.ticker}
    if not tickers:
        return []
    start = cutoff - timedelta(days=45)
    window = store.recent_trades(start.astimezone(UTC).isoformat(), cutoff.astimezone(UTC).isoformat())
    groups: dict[str, dict[str, Trade]] = {ticker: {} for ticker in sorted(tickers)}
    for trade in window:
        if (trade.chamber != "house" or trade.action != "purchase" or trade.ticker not in groups
                or not trade.district or trade.traded < start.date() or trade.asset_type.casefold() not in _STOCK_TYPES):
            continue
        groups[trade.ticker].setdefault(trade.district.upper(), trade)
    result = []
    for ticker, districts in groups.items():
        purchases = list({entry.person.casefold(): entry for entry in districts.values()}.values())
        references = [item for trade in purchases[:5] for item in _congress_item(trade)[1]]
        if len(purchases) < 2:
            continue
        text = (
            f"Seit {start:%d.%m.%Y} zeigen die geprüften Meldungen Käufe von {ticker} aus "
            f"{len(purchases)} unterschiedlichen House-Wahlkreisen mit unterschiedlichen Meldern. "
            "Die Zahl bezieht sich auf ausgewertete Meldungen, einschließlich offengelegter Familienkonten."
        )
        group = Evidence(
            id=_id(f"house-buys:{ticker}:{cutoff.isoformat()}"), kind="filing", provider="House Clerk · Financial News",
            title=f"{ticker} · Gemeldete Käufe aus mehreren House-Wahlkreisen", url=references[0].url,
            excerpt=f"[KONGRESS] {text}", data_as_of=cutoff.date().isoformat(),
        )
        result.append((ReportItem(kind="assessment", text=text, evidence_ids=[group.id] + [x.id for x in references]),
                       [group] + references))
    return result


def filing_news(
    store: FilingsStore, start: datetime, cutoff: datetime,
) -> tuple[list[ReportItem], list[Evidence]]:
    start_key, cutoff_key = start.astimezone(UTC).isoformat(), cutoff.astimezone(UTC).isoformat()
    sec_items: list[tuple[ReportItem, list[Evidence]]] = []
    signals: dict[tuple[date, date], dict[str, Holding]] = {}
    seen = set()
    for filing in store.recent_sec(start_key, cutoff_key):
        key = filing.cik, filing.period
        if key in seen or filing.amendment == "notice" or filing.filed < cutoff.date() - timedelta(days=7):
            continue
        seen.add(key)
        portfolio = store.portfolio(filing.cik, filing.period, cutoff=cutoff_key)
        if (not portfolio or not portfolio.previous_period or not portfolio.previous_links
                or filing.url not in portfolio.links or portfolio.combination):
            continue
        changed = [
            position for position in portfolio.positions
            if position.unit == "SH" and not position.option and position.change
            and position.movement in ("new", "increased", "reduced", "absent")
        ]
        if not changed:
            continue
        position = changed[0]
        signals.setdefault((filing.period, portfolio.previous_period), {}).setdefault(position.cusip, position)
        delta = position.change or 0
        before = position.quantity - delta
        relative = f"{delta / before:+.1%}".replace(".", ",").replace("%", " %") if before else "neu gemeldet"
        direction = "mehr" if delta > 0 else "weniger"
        text = (
            f"{filing.manager} meldet für {position.issuer} zum {filing.period:%d.%m.%Y} "
            f"{_number(position.quantity)} Stück. Das sind {_number(abs(delta))} Stück {direction} "
            f"als zum {portfolio.previous_period:%d.%m.%Y} ({relative})."
        )
        if filing.amendment != "original":
            text = f"Nachmeldung vom {filing.filed:%d.%m.%Y}. {text}"
        evidence = [Evidence(
            id=_id(f"{filing.url}:{position.cusip}"), kind="filing", provider="SEC EDGAR",
            title=f"{filing.manager} · 13F · {position.issuer}", url=filing.url,
            instrument=position.cusip, data_as_of=filing.period.isoformat(),
            excerpt=(f"[13F-EINZEL] {text} Eingereicht am {filing.filed:%d.%m.%Y}. "
                     f"Aktienklasse {position.security_class}, CUSIP {position.cusip}. "
                     "Vergleich der gemeldeten Stückzahlen. Kapitalmaßnahmen separat prüfen."),
        )]
        evidence.extend(Evidence(
            id=_id(url), kind="filing", provider="SEC EDGAR", title=f"{filing.manager} · 13F", url=url,
            excerpt=f"Amtliche Bestandstabelle zum {period:%d.%m.%Y}.", data_as_of=period.isoformat(),
        ) for period, links in ((filing.period, portfolio.links), (portfolio.previous_period, portfolio.previous_links))
            for url in dict.fromkeys(links) if url != filing.url)
        sec_items.append((ReportItem(
            kind="assessment", text=text, evidence_ids=[entry.id for entry in evidence],
        ), evidence))
        if len(sec_items) >= 3:
            break

    ptr_items: list[tuple[ReportItem, list[Evidence]]] = []
    recent_trades = [trade for trade in store.recent_trades(start_key, cutoff_key)
                     if trade.asset_type.casefold() in _STOCK_TYPES and trade.filed >= cutoff.date() - timedelta(days=7)]
    ptr_items.extend(_shared_house_buys(store, cutoff, [trade for trade in recent_trades[:3] if trade.action == "purchase"]))
    ptr_items.extend(_congress_item(trade) for trade in recent_trades[:3])

    selected = ([sec_items[0], ptr_items[0]] + sec_items[1:] + ptr_items[1:])[:3] if sec_items and ptr_items else (
        sec_items or ptr_items
    )
    evidence_by_id = {entry.id: entry for _, sources in sec_items + ptr_items for entry in sources}
    return [item for item, _ in selected[:3]], list(evidence_by_id.values()) + _fund_comparisons(store, cutoff_key, signals)
