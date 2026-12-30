from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zipfile import ZipFile

import httpx
from fastapi.testclient import TestClient

from agents import filing_chart, filings, pipeline
from agents.catalog import Catalog, Evidence, ReportSentiment
from agents.congress_filings import HouseReport, import_senate, parse_house_pages
from agents.filing_news import filing_news
from agents.filings import FilingsStore, Manager, Position, SecFiling, Trade
from agents.market_sources import SourceResult
from agents.models import AppSettings
from agents.primary_sources import PrimaryResult
from agents.sec_filings import Edgar, import_archives
from web.backend.main import app
from web.backend.routers import filings as router


def test_official_sec_archive_ranks_200_and_keeps_featured_managers(tmp_path):
    archive_path = tmp_path / "sec.zip"
    submissions, covers, values, positions = [], [], [], []
    for n in range(1, 203):
        accession = f"0000000000-26-{n:06}"
        submissions.append(f"{accession}\t14-AUG-2026\t13F-HR\t{n}\t30-JUN-2026")
        covers.append(f"{accession}\tManager {n}\t13F HOLDINGS REPORT")
        values.append(f"{accession}\t{n * 1000}")
        positions.append(f"{accession}\t037833100\tApple\tCOM\tSH\t\t{n}\t{n * 1000}")
    with ZipFile(archive_path, "w") as archive:
        for name, header, rows in (
            ("SUBMISSION", "ACCESSION_NUMBER FILING_DATE SUBMISSIONTYPE CIK PERIODOFREPORT", submissions),
            ("COVERPAGE", "ACCESSION_NUMBER FILINGMANAGER_NAME REPORTTYPE", covers),
            ("SUMMARYPAGE", "ACCESSION_NUMBER TABLEVALUETOTAL", values),
            ("INFOTABLE", "ACCESSION_NUMBER CUSIP NAMEOFISSUER TITLEOFCLASS SSHPRNAMTTYPE PUTCALL SSHPRNAMT VALUE", positions),
        ):
            archive.writestr(f"{name}.tsv", "\n".join([header.replace(" ", "\t"), *rows]))
    store = FilingsStore(tmp_path / "filings.db")
    managers = import_archives(store, [archive_path])
    ranked = [entry for entry in managers if entry.rank is not None]
    assert len(ranked) == 200
    assert ranked[0].name == "Manager 202"
    assert ranked[-1].name == "Manager 3"
    tracked = {entry.investor for entry in store.overview().managers if entry.rank is None}
    assert {"Bill Ackman", "Warren Buffett", "Mohnish Pabrai"} <= tracked
    current = store.portfolio(managers[0].cik)
    assert current.positions[0].quantity == 202
    assert current.positions[0].movement == "unknown"


def test_selected_investor_loads_two_latest_historical_holdings_periods(tmp_path, monkeypatch):
    store = FilingsStore(tmp_path / "filings.db")
    manager = Manager(cik="0001649339", rank=None, name="Scion Asset Management", period=date(2026, 6, 30), value=0)
    store.seed([manager], [])
    recent = {
        "form": ["13F-HR", "13F-HR", "13F-HR"],
        "reportDate": ["2025-09-30", "2025-06-30", "2025-03-31"],
        "filingDate": ["2025-11-03", "2025-08-14", "2025-05-15"],
        "accessionNumber": ["q3", "q2", "q1"],
        "primaryDocument": ["primary_doc.xml"] * 3,
    }

    def load_filing(entry, accession, _form, filed, period, _primary):
        return SecFiling(
            id=accession, cik=entry.cik, manager=entry.name, period=period, filed=filed,
            url=f"https://www.sec.gov/{accession}", value=1, amendment="original",
            positions=[Position(cusip="037833100", issuer="Apple", security_class="COM", unit="SH", quantity=1, value=1)],
        )

    with httpx.Client() as client:
        edgar = Edgar(client)
        monkeypatch.setattr(edgar, "request", lambda _: httpx.Response(200, json={"filings": {"recent": recent}}))
        monkeypatch.setattr(edgar, "load_filing", load_filing)
        assert edgar.sync(store, [manager]) == (2, 0)
    assert store.portfolio(manager.cik).periods == [date(2025, 9, 30), date(2025, 6, 30)]


def test_portfolio_compares_quantities_and_uses_both_original_sources(tmp_path):
    store = FilingsStore(tmp_path / "filings.db")
    prior, current = date(2026, 6, 30), date(2026, 9, 30)
    now = datetime.now(UTC)
    cik = "0001067983"
    apple = Position(cusip="037833100", issuer="Apple", security_class="COM", unit="SH", quantity=100, value=400)
    apple_later = apple.model_copy(update={"value": 700})
    example = apple.model_copy(update={"cusip": "012345678", "issuer": "Example", "quantity": 900, "value": 900})
    a = SecFiling(id="a", cik=cik, manager="Manager", period=prior, filed=prior, value=400,
                  url="https://www.sec.gov/a", amendment="original", positions=[apple])
    b = SecFiling(id="b", cik=cik, manager="Manager", period=current, filed=now.date(), value=1600,
                  url="https://www.sec.gov/b", amendment="original", positions=[apple_later, example])
    store.seed([Manager(cik=cik, rank=1, name="Manager", value=400, period=prior)], [a])
    store.add_sec([b])
    portfolio = store.portfolio(cik)
    assert [(holding.issuer, holding.change) for holding in portfolio.positions] == [("Example", 900), ("Apple", 0)]
    latest = datetime.now(UTC)
    items, evidence = filing_news(store, now - timedelta(hours=1), latest)
    assert len(items) == 1
    assert "Example" in items[0].text
    assert {entry.url for entry in evidence} == {a.url, b.url}
    assert not filing_news(store, latest, latest + timedelta(hours=1))[0]


def test_filing_comparison_preserves_gross_activity_and_excludes_withheld_tables(tmp_path, monkeypatch):
    store = FilingsStore(tmp_path / "filings.db")
    before, after = date(2026, 6, 30), date(2026, 9, 30)
    cutoff = datetime(2026, 11, 20, 7, tzinfo=UTC)
    start = cutoff - timedelta(hours=3)
    monkeypatch.setattr(filings, "clock", lambda: (cutoff - timedelta(hours=1)).isoformat())
    position = Position(cusip="037833100", issuer="Apple", security_class="COM", unit="SH", quantity=100, value=1000)

    def filing(cik, period, positions):
        return SecFiling(id=f"{cik}-{period}", cik=cik, manager=f"Manager {cik}", period=period,
                         filed=period if period == before else cutoff.date(), value=1000,
                         url=f"https://www.sec.gov/{cik}/{period}", amendment="original", positions=positions)

    ciks = ["1", "2", "3"]
    store.seed([Manager(cik=cik, rank=int(cik), name=f"Manager {cik}", period=before, value=1000) for cik in ciks],
               [filing(cik, before, [position]) for cik in ciks])
    for cik, quantity in zip(ciks, (170, 60, 0), strict=True):
        current = position.model_copy(update={"quantity": quantity}) if quantity else position.model_copy(update={
            "cusip": "000000000", "quantity": 0, "value": 0,
        })
        store.add_sec([filing(cik, after, [current])])

    assert all(holding.movement != "absent" for holding in store.portfolio("3").positions)
    items, evidence = filing_news(store, start, cutoff)
    assert "+70,0 %" in items[0].text and "-40,0 %" in items[1].text
    gross = next(item for item in evidence if item.excerpt.startswith("[13F-VERGLEICH]"))
    assert "Bruttoaufbau 70, Bruttoabbau 40, Nettosaldo +30 Stück (+15,0 %)" in gross.excerpt
    assert "2 Melder" in gross.excerpt


def test_congress_chart_marks_trade_date_from_verified_source(tmp_path, monkeypatch):
    filing = Evidence(
        id="house", kind="filing", title="House PTR", excerpt="[KONGRESS] Ein gemeldeter Kauf.",
        provider="House Clerk", url="https://example.gov/ptr", instrument="NVDA", data_as_of="2026-11-05",
    )
    quote = Evidence(
        id="quote", kind="quote", title="Nvidia", provider="Trade Republic", excerpt="LSX",
        url="https://example.org/quote", instrument="US67066G1040",
    )
    prices = [filing_chart.DailyClose(date=date(2026, 11, i), close=150 + i) for i in range(1, 12)]
    monkeypatch.setattr(filing_chart, "_history", lambda *_: prices)
    monkeypatch.setattr(filing_chart, "report_charts_dir", lambda _: tmp_path)
    chart, price_source = filing_chart.filing_window_chart("2026-11-26", [filing], {"NVDA": quote})
    assert chart.evidence_ids == [price_source.id, filing.id]
    assert "05.11.2026" in chart.caption
    assert 'stroke-dasharray="4 4"' in (tmp_path / chart.url.rsplit("/", 1)[1]).read_text()
    assert not filing_chart.filing_window_chart("2026-11-26", [filing], {})


def test_house_multiline_ocr_trade_and_deduplication(tmp_path, monkeypatch):
    store = FilingsStore(tmp_path / "filings.db")
    report = HouseReport("house:123", "Jamie Example", "NY01", date(2026, 11, 18), "https://example.gov/123.pdf")
    trades, review = parse_house_pages(report, [(
        "SP A Company Common P 10/20/2026 11/05/2026 $15,001 -\n"
        "Stock (ACME) [ST] $50,000\n"
        "FILING Status: New\n"
        "U.S. Treasury Note [GS] P 10/20/2026 11/05/2026 $50,001 - $100,000",
        True,
    )])
    assert not review
    assert [(entry.asset, entry.ticker, entry.owner) for entry in trades] == [
        ("A Company Common Stock", "ACME", "Ehepartner"), ("U.S. Treasury Note", None, "Nicht ausgewiesen"),
    ]
    assert trades[0].amount == "$15,001 - $50,000"
    store.save_ptr("house", report.id, report.filed, report.url, trades)
    store.save_ptr("house", report.id, report.filed, report.url, trades)
    monkeypatch.setattr(router, "filings_store", lambda: store)
    response = TestClient(app).get("/api/filings/trades", params={"stocks_only": True, "q": "ACME"})
    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert TestClient(app).get("/api/filings/trades", params={"q": "%"}).json()["total"] == 0


def test_senate_manual_import_records_partial_coverage(tmp_path):
    store = FilingsStore(tmp_path / "filings.db")
    html = """
    <table>
      <tr><th>Transaction Date</th><th>Owner</th><th>Ticker</th><th>Asset Name</th>
        <th>Asset Type</th><th>Type</th><th>Amount</th></tr>
      <tr><td>10/09/2026</td><td>Spouse</td><td>ACME</td><td>Example Inc.</td>
        <td>Stock</td><td>Purchase</td><td>$1,001 - $15,000</td></tr>
    </table>
    """
    source = "https://efdsearch.senate.gov/search/view/ptr/12345678-abcd-1234-abcd-123456789012/"
    assert import_senate(store, html, source, "Jamie Example", date(2026, 11, 1)) == 1
    assert store.trade_page("senate", "purchase", "", 25, 0, stocks_only=True).total == 1
    assert store.overview().sources[-1].status == "partial"


def test_daily_pipeline_freezes_source_links_and_avoids_repeats(tmp_path, monkeypatch):
    store = FilingsStore(tmp_path / "filings.db")
    catalog = Catalog(tmp_path / "news.db")
    cutoff = datetime(2026, 11, 21, 5, tzinfo=UTC)
    day = cutoff.date()
    url = "https://disclosures-clerk.house.gov/public_disc/ptr-pdfs/2026/123.pdf#page=2"
    monkeypatch.setattr(filings, "clock", lambda: (cutoff - timedelta(hours=1)).isoformat())
    trade = Trade(
        line=1, chamber="house", person="Jamie Example", owner="Ehepartner", asset="Example Inc.",
        ticker="EXM", asset_type="ST", action="purchase", traded=day - timedelta(days=2),
        filed=day - timedelta(days=1), amount="$1,001 - $15,000", page=2, url=url,
    )
    store.save_ptr("house", "house:123", trade.filed, url, [trade])
    monkeypatch.setattr(pipeline, "catalog", lambda: catalog)
    monkeypatch.setattr(pipeline, "filings_store", lambda: store)
    monkeypatch.setattr(pipeline, "now", lambda: cutoff)
    monkeypatch.setattr(pipeline, "fetch_latest_videos", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(pipeline, "collect_primary_sources", lambda *_args, **_kwargs: PrimaryResult([], None, "Test"))
    monkeypatch.setattr(pipeline, "collect_market_indices", lambda *_args: SourceResult([], "Test"))
    monkeypatch.setattr(pipeline, "capital_iq_fundamentals", lambda *_args: SourceResult([], "Test"))
    monkeypatch.setattr(pipeline, "find_focus_candidates", lambda *_args: [])
    monkeypatch.setattr(pipeline, "summarize", lambda *_args, **_kwargs: (None, [], ReportSentiment(), []))

    job = catalog.enqueue("pipeline", day.isoformat(), day.isoformat())
    first = pipeline.run_daily_pipeline(AppSettings(), day.isoformat(), job=job)
    assert len(first.filing_items) == 1
    assert "Ehepartner" in first.filing_items[0].text
    assert first.evidence[0].url == url
    catalog.finish(job)

    item = Evidence(id="other", kind="primary", provider="Test", title="Test", url="https://example.org", excerpt="Testmeldung")
    monkeypatch.setattr(pipeline, "collect_primary_sources", lambda *_args, **_kwargs: PrimaryResult([item], None, "Test"))
    monkeypatch.setattr(pipeline, "summarize", lambda *_args, **_kwargs: (None, [], ReportSentiment(), []))
    job = catalog.enqueue("pipeline", day.isoformat(), day.isoformat())
    second = pipeline.run_daily_pipeline(AppSettings(), day.isoformat(), job=job)
    assert not second.filing_items
    assert catalog.edition(day.isoformat(), first.version) == first
