import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from fastapi.testclient import TestClient

from agents import catalog as store
from agents import config, daily_report, fetcher, market_indices, market_sources, paths, pipeline, report_chart, primary_sources, scheduled_report
from agents.catalog import Edition, Evidence, ReportChart, ReportItem
from agents.filings import FilingsStore
from agents.market_sources import SourceResult, parse_trade_republic_quote
from agents.models import AppSettings, SourceVideo, TranscriptSegment, WatchlistStock, YouTubeChannel
from web.backend.main import app

DAY = "2026-11-18"
CLOCK = datetime(2026, 11, 18, 6, tzinfo=UTC)


def video() -> SourceVideo:
    return SourceVideo(
        video_id="example-1", channel_id="channel-1", channel_name="Testkanal", title="Video zum Zinsausblick",
        published_at=CLOCK.replace(hour=2), url="https://www.youtube.com/watch?v=example-1",
    )


def isolated_catalog(monkeypatch, tmp_path):
    for attr, value in (
        ("DATA_DIR", tmp_path), ("RAW_DIR", tmp_path / "raw"), ("JOBS_DIR", tmp_path / "jobs"),
    ):
        monkeypatch.setattr(store, attr, value)
        monkeypatch.setattr(paths, attr, value)
    monkeypatch.setattr(pipeline, "DATA_DIR", tmp_path)
    filings = FilingsStore(tmp_path / "filings.sqlite3")
    monkeypatch.setattr(pipeline, "filings_store", lambda: filings)
    monkeypatch.setattr(config, "PIPELINE_STATUS_PATH", tmp_path / "state.json")
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    monkeypatch.setattr(config, "SETTINGS_RUNTIME_PATH", tmp_path / "settings.runtime.json")
    monkeypatch.setattr(config, "SETTINGS_LOCAL_PATH", tmp_path / "settings.local.json")
    monkeypatch.setattr(pipeline, "collect_market_indices", lambda _: SourceResult([], "Keine Indexdaten im Test."))
    monkeypatch.setattr(primary_sources, "PRIMARY_SOURCES_PATH", tmp_path / "primary-sources.json")
    monkeypatch.setattr(scheduled_report, "STATUS_PATH", tmp_path / "morning-run.json")
    store.catalog.cache_clear()
    return store.catalog()


def test_atomic_queue_and_historical_transcript(monkeypatch, tmp_path):
    db = isolated_catalog(monkeypatch, tmp_path)
    item = video()
    db.register(DAY, [item])
    assert db.videos()[0].status == "pending"

    with ThreadPoolExecutor(max_workers=8) as workers:
        ids = list(workers.map(lambda _: pipeline.enqueue_transcript(item.video_id).id, range(12)))
    assert len(set(ids)) == 1
    assert db.videos(status="queued")[0].video_id == item.video_id
    assert db.claim().id == ids[0]
    assert db.claim() is None
    db.recover_interrupted()
    job = db.claim()
    assert job.id == ids[0]

    item.transcript = "Beleg aus der ersten Fassung."
    item.transcript_status = "completed"
    item.transcript_source = "captions"
    db.save_transcript(item, [TranscriptSegment(start_seconds=41, end_seconds=48, text=item.transcript)])
    db.finish(job)
    first = db.video(item.video_id).transcript
    item.transcript = "Überarbeiteter Wortlaut."
    db.save_transcript(item, [])
    assert db.video(item.video_id).transcript.text == item.transcript
    assert db.video(item.video_id, first.id).transcript.text == "Beleg aus der ersten Fassung."
    store.catalog.cache_clear()


def test_report_publishes_cited_codex_edition_and_keeps_previous_on_failure(monkeypatch, tmp_path):
    db = isolated_catalog(monkeypatch, tmp_path)
    settings = AppSettings.model_validate({
        "agent": {"editorial_model": "claude-opus-5-5"},
        "youtube": {"api_key": "fixture", "channels": [
            {"id": "channel-1", "name": "Testkanal"},
            {"id": "silent", "name": "Ohne aktuelles Video"},
        ]},
    })
    monkeypatch.setattr(pipeline, "now", lambda: CLOCK)
    monkeypatch.setattr(pipeline, "fetch_latest_videos", lambda *args, **kwargs: [video()])

    def transcribe(_settings, _day, item, *, force, keep_segments):
        assert not force and keep_segments
        return item.model_copy(update={
            "transcript": "Die Analystin erwartet unveränderte Zinsen.",
            "transcript_status": "completed",
            "transcript_source": "captions",
        })

    monkeypatch.setattr(pipeline, "transcribe_source_video", transcribe)
    monkeypatch.setattr(pipeline, "read_segments", lambda *args: [
        TranscriptSegment(start_seconds=734, end_seconds=789, text="Die Analystin erwartet unveränderte Zinsen."),
        TranscriptSegment(start_seconds=801, end_seconds=823, text="An den Aktienmärkten überwiegt Zurückhaltung. Broadcom meldet neue Quartalszahlen."),
    ])
    requests = []

    def focus_quotes(stocks, watchlist):
        requests.append(([stock.ticker for stock in stocks], watchlist))
        return {"AVGO": Evidence(
            id="tr-US11135F1012", kind="quote", provider="Trade Republic", title="Broadcom",
            url=market_sources.TRADE_REPUBLIC_URL, excerpt="Geld-Brief-Mitte", mid=100,
        )}

    monkeypatch.setattr(pipeline, "trade_republic_focus_quotes", focus_quotes)
    fundamental = Evidence(
        id="capital-iq-avgo", kind="fundamental", provider="S&P Capital IQ", title="Broadcom · Kennzahlen",
        url="https://example.org/avgo", excerpt="Umsatz im letzten gemeldeten Quartal 10 Mrd. USD.",
    )
    filing = Evidence(
        id="sec-avgo", kind="filing", provider="SEC EDGAR", title="Broadcom · 13F",
        url="https://example.org/13f", excerpt="[13F-EINZEL] Broadcom: gemeldeter Bestand +10 %.",
    )
    chart = ReportChart(title="Broadcom im Berichtsquartal", description="Beobachtungszeitraum", evidence_ids=[filing.id])
    chart_price = Evidence(
        id="prices-avgo", kind="quote", provider="Nasdaq Historical Data", title="Broadcom · USD",
        url="https://example.org/avgo/history", excerpt="Offizielle Schlusskurse",
    )
    monkeypatch.setattr(pipeline, "capital_iq_fundamentals", lambda *_: SourceResult([fundamental], "Kennzahlen im Test."))
    monkeypatch.setattr(pipeline, "filing_news", lambda *_: ([], [filing]))
    monkeypatch.setattr(pipeline, "filing_window_chart", lambda *_: (chart, chart_price))
    index = Evidence(
        id="index-GSPC-2026-11-17", kind="index", provider="Yahoo Finance", title="S&P 500",
        url="https://example.test/chart", excerpt="Tagesveränderung -2,00 %.", session_change_percent=-2,
    )
    monkeypatch.setattr(pipeline, "collect_market_indices", lambda _: SourceResult([index], "Ein Indexbeleg."))

    def pick_focus(prompt, _model, _timeout, schema, _effort):
        assert schema is daily_report.FocusCandidates
        assert "v-example-1-1-1" in prompt and filing.id in prompt
        return json.dumps({"focus_stocks": [
            {"ticker": "AVGO", "name": "Broadcom", "reason": "Meldet Quartalszahlen.", "evidence_ids": ["v-example-1-1-1"]},
        ]})

    def summarize(prompt, model, timeout):
        assert model == "gpt-6.2-sol"
        assert "v-example-1-1-0" in prompt and timeout > 0
        assert index.id in prompt and index.excerpt in prompt
        assert all(ref in prompt for ref in (filing.id, fundamental.id, chart_price.id, "tr-US11135F1012", chart.title))
        return """{
            "headline":"Analystin erwartet stabile Zinsen",
            "lead":{"text":"Die Analystin erwartet stabile Zinsen.","evidence_ids":["v-example-1-1-0"]},
            "sections":[
                {"heading":"Erwartungen","text":"Erfundener Beleg.","evidence_ids":["nicht-vorhanden"]}
            ],
            "market_sentiment":{"text":"Die Aktienmärkte bleiben zurückhaltend.","evidence_ids":["v-example-1-1-1"]},
            "channel_sentiment":[
                {"channel_id":"channel-1","text":"Der Kanal rechnet mit stabilen Zinsen.","evidence_ids":["v-example-1-1-0"]},
                {"channel_id":"silent","text":"Diese Quelle gehört einem anderen Kanal.","evidence_ids":["v-example-1-1-0"]}
            ],
            "focus_stocks":[
                {"ticker":"MSFT","name":"Microsoft","reason":"Reine Behauptung.","evidence_ids":["v-example-1-1-0"]},
                {"ticker":"AVGO","name":"Broadcom","reason":"Das Unternehmen meldet Quartalszahlen.","evidence_ids":["v-example-1-1-1"]}
            ]
        }"""

    monkeypatch.setattr(daily_report, "_complete_structured", pick_focus)
    monkeypatch.setattr(daily_report, "_complete", summarize)
    first = pipeline.run_daily_pipeline(settings, DAY)
    assert (first.version, first.model, first.items[0].evidence_ids) == (
        1, "gpt-6.2-sol", ["v-example-1-1-0"],
    )
    assert first.headline == "Analystin erwartet stabile Zinsen"
    assert first.sentiment.market.evidence_ids == ["v-example-1-1-1"]
    assert any(item.id == "v-example-1-1-1" for item in first.evidence)
    assert first.sentiment.channels[0].evidence_ids == ["v-example-1-1-0"]
    assert first.sentiment.channels[0].video_title == video().title
    assert first.sentiment.channels[0].video_published_at == video().published_at
    assert first.coverage.capital_iq == "optional"
    assert requests == [(["AVGO"], [])]
    assert first.coverage.quotes == first.coverage.requested_quotes == 1
    assert [(stock.ticker, stock.quote_id) for stock in first.stock_focus] == [("AVGO", "tr-US11135F1012")]
    assert index in first.evidence
    assert first.coverage.transcripts == first.coverage.videos == 1
    assert first.sentiment.channels[1].evidence_ids == []
    assert "kein aktuelles Video" in first.sentiment.channels[1].text
    assert len(first.items) == 2
    assert first.chart == chart
    assert {filing.id, fundamental.id, chart_price.id} <= {source.id for source in first.evidence}
    assert next(i for i, event in enumerate(first.events) if event.stage == "Charts") < next(
        i for i, event in enumerate(first.events) if event.stage == "Redaktion"
    )
    assert first.evidence[0].start_seconds == 734
    assert pipeline.run_daily_pipeline(settings, DAY).version == 2
    assert db.edition(DAY, 1) == first

    monkeypatch.setattr(pipeline, "fetch_latest_videos", lambda *args, **kwargs: [])
    monkeypatch.setattr(pipeline, "filing_news", lambda *_: ([], []))
    monkeypatch.setattr(pipeline, "capital_iq_fundamentals", lambda *_: SourceResult([], "Test."))
    monkeypatch.setattr(pipeline, "trade_republic_focus_quotes", lambda *_: {})
    monkeypatch.setattr(pipeline, "collect_market_indices", lambda _: SourceResult([], "Keine Indexdaten im Test."))
    job = pipeline.enqueue_pipeline_run(DAY)
    assert pipeline.process_next_catalog_job(settings).status == "failed"
    assert db.edition(DAY).version == 1
    assert db.edition(DAY, 2).version == 2
    assert db.edition_for_job(job.id) is None
    store.catalog.cache_clear()


def test_settings_do_not_export_secrets_and_http_access_is_protected(monkeypatch, tmp_path):
    db = isolated_catalog(monkeypatch, tmp_path)
    monkeypatch.setenv("FINNEWS_REQUIRE_AUTH", "1")
    monkeypatch.setenv("FINNEWS_HTTP_PASSWORD", "fixture-password")
    config.save_settings(AppSettings.model_validate({"youtube": {"api_key": "fixture-api-key"}}))
    config.SETTINGS_LOCAL_PATH.write_text(json.dumps({
        "capital_iq": {"username": "fixture-user", "password": "fixture-sso-password"},
    }))
    db.register(DAY, [video()])
    client = TestClient(app)
    assert client.get("/healthz").status_code == 200
    assert client.get("/api/videos").status_code == 401
    auth = ("financial-news", "fixture-password")
    assert client.get("/api/videos", auth=auth).json()[0]["video_id"] == "example-1"
    reply = client.get("/api/settings", auth=auth)
    assert reply.status_code == 200
    assert "fixture-sso-password" not in reply.text and "fixture-api-key" not in reply.text
    assert client.put("/api/settings", auth=auth, json=reply.json()).status_code == 200
    assert "fixture-sso-password" not in config.SETTINGS_RUNTIME_PATH.read_text()
    assert config.load_settings().youtube.api_key == "fixture-api-key"
    assert config.load_settings().capital_iq.password == "fixture-sso-password"
    assert client.post(
        "/api/videos/example-1/transcription", auth=auth, headers={"Origin": "https://wrong.example"},
    ).status_code == 403
    assert client.post("/api/videos/example-1/transcription", auth=auth).status_code == 202
    store.catalog.cache_clear()


def test_trade_republic_quotes_keep_their_public_provenance():
    later = CLOCK.replace(second=1)
    quote = parse_trade_republic_quote({
        "bid": {"price": "465.11", "time": int(CLOCK.timestamp() * 1000)},
        "ask": {"price": "465.23", "time": int(later.timestamp() * 1000)},
    }, {
        "isin": "US5949181045", "name": "Microsoft",
        "listings": [
            {"slug": "XNAS", "currencyId": "USD", "active": True},
            {"slug": "LSX", "currencyId": "EUR", "active": True},
        ],
    }, "US5949181045", later)
    assert isinstance(quote, Evidence)
    assert (quote.bid, round(quote.mid, 2), quote.ask, quote.currency) == (465.11, 465.17, 465.23, "EUR")
    assert quote.data_as_of == CLOCK.isoformat()
    assert (quote.bid_at, quote.ask_at, quote.observed_at) == (CLOCK, later, later)
    assert quote.source_endpoint == "wss://api.traderepublic.com"


def test_trade_republic_month_history_uses_completed_sessions():
    def bar(days_before, close):
        return {"time": int((CLOCK - timedelta(days=days_before)).timestamp() * 1000), "close": close}

    payload = {
        "resolution": 86_400_000,
        "aggregates": [bar(7, "10.2"), bar(0, "12"), bar(26, "9.5"), bar(34, "9.1"), bar(5, "NaN")],
    }
    points = market_sources._completed_daily_closes(payload, CLOCK)
    assert [(str(point.date), point.close) for point in points] == [("2026-10-23", 9.5), ("2026-11-11", 10.2)]
    assert market_sources._completed_daily_closes({**payload, "resolution": 14_400_000}, CLOCK) == []


def test_index_change_uses_last_two_available_sessions_before_edition_day():
    day = datetime(2026, 11, 23, tzinfo=UTC)
    responses = []

    def fetch(request):
        responses.append(request.url.host)
        if request.url.host == "query1.finance.yahoo.com":
            return httpx.Response(429)
        assert request.url.params["interval"] == "1d"
        return httpx.Response(200, json={"chart": {"result": [{
            "meta": {"symbol": "^NDX", "instrumentType": "INDEX", "dataGranularity": "1d"},
            "timestamp": [int((day.replace(hour=14) - timedelta(days=delta)).timestamp()) for delta in (4, 3, 2, 0)],
            "indicators": {"quote": [{"close": [26517.05, 25028.98, None, 99999]}]},
        }]}})

    with httpx.Client(transport=httpx.MockTransport(fetch)) as client:
        result = market_indices._market_index(client, day.date(), *market_indices.INDICES[1])

    assert responses == ["query1.finance.yahoo.com", "query2.finance.yahoo.com"]
    assert result is not None
    assert result.data_as_of == "2026-11-20"
    assert result.price_history[0].date.isoformat() == "2026-11-19"
    assert result.session_change_percent == -5.61


def test_trade_republic_connection_uses_only_public_topics(monkeypatch):
    isin = "US5949181045"
    received = iter([
        "connected",
        "99 D {unexpected}",
        '2 A {"isin":"US5949181045","name":"Microsoft","listings":[{"slug":"LSX","active":true,"currencyId":"EUR"}]}',
        '1 A {"bid":{"price":"463.2","time":1795030104238},"ask":{"price":"463.4","time":1795030104239}}',
        '3 E {"code":"NOT_AVAILABLE"}',
        '4 E {"code":"NOT_AVAILABLE"}',
        "5 C",
        "6 C",
    ])
    sent = []

    class Socket:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def send(self, message):
            sent.append(message)

        def recv(self, *, timeout):
            assert timeout > 0
            return next(received)

    def connect(url, **options):
        assert url == "wss://api.traderepublic.com"
        assert "additional_headers" not in options
        return Socket()

    monkeypatch.setattr(market_sources, "connect", connect)
    result = market_sources.trade_republic_quotes([
        WatchlistStock(ticker="MSFT", isin=isin), WatchlistStock(ticker="OTHER", isin="US0000000001"),
    ])
    assert result.incomplete and len(result.evidence) == 1
    assert result.evidence[0].instrument == isin
    assert sent[0].startswith("connect 31 ")
    assert set(json.loads(sent[0].split(" ", 2)[2])) == {
        "locale", "platformId", "clientId", "platformVersion", "clientVersion",
    }
    topics = [json.loads(message.split(" ", 2)[2]) for message in sent[1:]]
    assert [topic["type"] for topic in topics] == ["ticker", "instrument", "aggregateHistoryLight"] * 2
    assert topics[2] == {
        "type": "aggregateHistoryLight", "id": f"{isin}.LSX", "range": "1m", "resolution": 86_400_000,
    }
    assert result.evidence[0].price_history == []



def test_briefing_chart_uses_the_same_closed_sessions_for_each_stock():
    cutoff = CLOCK.replace(hour=12)

    def quote(isin, name, previous, latest, latest_day="2026-11-17"):
        return Evidence(
            id=f"tr-{isin}", kind="quote", provider="Trade Republic", title=name,
            url=market_sources.TRADE_REPUBLIC_URL, excerpt="Tagesschlusskurse", mid=42,
            instrument=isin, currency="EUR", venue="LSX",
            source_endpoint=market_sources.TRADE_REPUBLIC_SOCKET,
            price_history=[
                {"date": "2026-11-16", "close": previous}, {"date": latest_day, "close": latest},
                {"date": "2026-11-18", "close": 150},
            ],
        )

    spot = [quote("US5949181045", "Microsoft", 100, 102), quote("DE0007164600", "SAP", 100, 99)]
    stale = quote("US0000000001", "Stale", 100, 120, latest_day="2026-11-13")
    chart = report_chart.edition_quote_chart([*spot, stale], cutoff)
    assert chart is not None and "Microsoft +2,0 %" in chart.description
    assert "16.11.2026 bis 17.11.2026" in chart.description
    assert chart.url is None
    assert chart.evidence_ids == [item.id for item in spot]
    assert [item.change for item in chart.points] == pytest.approx([2, -1])
    assert report_chart.edition_quote_chart(spot[:1], cutoff) is None


def test_primary_sources_admit_only_timed_official_notices(monkeypatch, tmp_path):
    isolated_catalog(monkeypatch, tmp_path)
    config_path = primary_sources.PRIMARY_SOURCES_PATH
    config_path.write_text(json.dumps({
        "feeds": [{"provider": "Issuer", "url": "https://issuer.example/feed"}],
        "notices": [
            {"provider": "Issuer", "url": "https://issuer.example/confirmed", "title": "Bestätigt",
             "summary": "Die bestätigte Meldung.", "published_at": "2026-11-18T03:30:00Z", "lead": True},
            {"provider": "Issuer", "url": "https://issuer.example/future", "title": "Zu spät",
             "summary": "Nach dem Redaktionsschluss.", "published_at": "2026-11-18T11:59:00Z", "lead": True},
        ],
    }))
    xml = b"""<rss><channel>
    <item><title>Offizielle Meldung</title><link>/official</link>
    <pubDate>Wed, 18 Nov 2026 04:05:00 GMT</pubDate><description>&lt;p&gt;Offizielle Angaben&lt;/p&gt;</description></item>
    <item><title>Fremder Link</title><link>https://other.example/post</link>
    <pubDate>Wed, 18 Nov 2026 04:05:00 GMT</pubDate></item>
    <item><title>Alte Meldung</title><link>/old</link>
    <pubDate>Tue, 17 Nov 2026 01:00:00 GMT</pubDate></item>
    </channel></rss>"""
    monkeypatch.setattr(primary_sources, "_read_feed", lambda _, source: primary_sources._feed_notices(source, xml))

    result = primary_sources.collect_primary_sources(CLOCK, lookback_hours=24)
    assert [item.title for item in result.evidence] == ["Bestätigt", "Offizielle Meldung"]
    assert all(item.kind == "primary" for item in result.evidence)
    assert result.evidence[1].data_as_of == "2026-11-18T04:05:00+00:00"
    assert result.required_lead == result.evidence[0].id
    store.catalog.cache_clear()


def test_title_story_requires_curated_primary_citation(monkeypatch):
    primary = Evidence(
        id="p-confirmed", kind="primary", provider="Issuer", title="Bestätigt",
        url="https://issuer.example/confirmed", excerpt="Der endgültige Ausgabepreis beträgt 83 USD.",
        data_as_of="2026-11-18T03:30:00Z",
    )
    clip = Evidence(
        id="v-forecast", kind="video", provider="Testkanal", title="Prognose",
        url="https://www.youtube.com/watch?v=example-1", excerpt="Der Ausgabepreis könnte höher liegen.",
        data_as_of="2026-11-17T20:00:00Z",
    )
    response = {
        "headline": "Bestätigte Meldung",
        "lead": {"text": "Der Ausgabepreis beträgt 83 US-Dollar.", "evidence_ids": [clip.id]},
        "sections": [], "market_sentiment": None, "channel_sentiment": [], "focus_stocks": [],
    }

    def complete(prompt, *_):
        assert "p-confirmed" in prompt and "v-forecast" in prompt and "2026-11-18T03:30:00Z" in prompt
        return json.dumps(response)

    monkeypatch.setattr(daily_report, "_complete", complete)
    with pytest.raises(ValueError, match="Primärbelege"):
        daily_report.summarize(AppSettings(), DAY, [primary, clip], cutoff=CLOCK, coverage={},
                               required_lead=primary.id)
    response["lead"]["evidence_ids"] = [primary.id]
    headline, items, _, _ = daily_report.summarize(
        AppSettings(), DAY, [primary, clip], cutoff=CLOCK, coverage={}, required_lead=primary.id,
    )
    assert headline == "Bestätigte Meldung"
    assert items[0].evidence_ids == [primary.id]


def fake_publish(db, job, clock, *, editorial=True):
    headline = "Geprüfte Titelgeschichte" if editorial else None
    db.publish(Edition(
        date=job.date, job_id=job.id, cutoff=clock, model="gpt-6.2-sol" if editorial else None,
        quality="complete" if editorial else "partial", headline=headline,
        items=[ReportItem(kind="assessment", text="Test", evidence_ids=["fixture"])], evidence=[],
    ))
    return db.finish(job)


def test_morning_monitor_waits_for_its_own_issue_and_reuses_it(monkeypatch, tmp_path):
    db = isolated_catalog(monkeypatch, tmp_path)
    early = CLOCK.replace(hour=0, minute=30)
    morning = CLOCK.replace(hour=4, minute=8)
    monkeypatch.setattr(store, "now", lambda: early)
    manual = pipeline.enqueue_pipeline_run(DAY)
    fake_publish(db, db.claim(manual.id), early)
    monkeypatch.setattr(store, "now", lambda: morning)
    monkeypatch.setattr(scheduled_report, "now", lambda: morning)

    calls = []
    def wait(_):
        pending = scheduled_report.read_morning_run()
        assert pending.status == "waiting" and pending.job_id != manual.id
        calls.append(pending.job_id)
        fake_publish(db, db.claim(pending.job_id), morning)

    monkeypatch.setattr(scheduled_report, "time", SimpleNamespace(monotonic=lambda: 0, sleep=wait))
    result = scheduled_report.monitor_morning_run(DAY)
    assert result.status == "published" and result.version == 2
    assert result.job_id == calls[0] and db.job(result.job_id).target == f"{DAY}@morning"
    assert scheduled_report.monitor_morning_run(DAY).job_id == result.job_id
    assert len(calls) == 1
    store.catalog.cache_clear()


def test_morning_monitor_rejects_fallback_and_can_retry(monkeypatch, tmp_path):
    db = isolated_catalog(monkeypatch, tmp_path)
    morning = CLOCK.replace(hour=4, minute=8)
    monkeypatch.setattr(store, "now", lambda: morning)
    monkeypatch.setattr(scheduled_report, "now", lambda: morning)
    issued = []

    def finish(_):
        monitor = scheduled_report.read_morning_run()
        issued.append(monitor.job_id)
        fake_publish(db, db.claim(monitor.job_id), morning, editorial=len(issued) > 1)

    monkeypatch.setattr(scheduled_report, "time", SimpleNamespace(monotonic=lambda: 0, sleep=finish))
    with pytest.raises(pipeline.PipelineError, match="kein redaktionelles Briefing"):
        scheduled_report.monitor_morning_run(DAY)
    assert scheduled_report.read_morning_run().status == "failed"
    result = scheduled_report.monitor_morning_run(DAY)
    assert result.status == "published" and issued == [issued[0], result.job_id]
    assert issued[0] != issued[1]
    store.catalog.cache_clear()


def test_morning_monitor_times_out_and_keeps_failure_visible(monkeypatch, tmp_path):
    isolated_catalog(monkeypatch, tmp_path)
    morning = CLOCK.replace(hour=4, minute=8)
    monkeypatch.setattr(scheduled_report, "now", lambda: morning)
    elapsed = iter([0, 0, 0, 2])
    monkeypatch.setattr(scheduled_report, "time", SimpleNamespace(monotonic=lambda: next(elapsed), sleep=lambda _: None))
    with pytest.raises(pipeline.PipelineError, match="Wartezeit"):
        scheduled_report.monitor_morning_run(DAY, timeout_seconds=1)
    response = TestClient(app).get("/api/status")
    assert response.status_code == 200
    assert response.json()["morning_run"]["status"] == "failed"
    store.catalog.cache_clear()



def test_archive_keeps_morning_and_lists_afternoon_as_supplement(monkeypatch, tmp_path):
    db = isolated_catalog(monkeypatch, tmp_path)
    monkeypatch.setattr(store, "now", lambda: CLOCK.replace(hour=0, minute=30))
    job = db.claim(pipeline.enqueue_pipeline_run(DAY).id)
    fake_publish(db, job, CLOCK.replace(hour=0, minute=30))

    monkeypatch.setattr(store, "now", lambda: CLOCK.replace(hour=4, minute=7))
    job = db.claim(pipeline.enqueue_pipeline_run(DAY, scheduled=True).id)
    fake_publish(db, job, CLOCK.replace(hour=4, minute=7))

    monkeypatch.setattr(store, "now", lambda: CLOCK.replace(hour=14, minute=6))
    job = db.claim(pipeline.enqueue_pipeline_run(DAY).id)
    fake_publish(db, job, CLOCK.replace(hour=14, minute=6), editorial=False)

    client = TestClient(app)
    latest = client.get("/api/briefings/latest").json()
    assert latest["edition"]["version"] == 2 and latest["edition"]["morning"]
    assert db.editions()[0].version == 2
    assert [(row["version"], row["kind"]) for row in latest["edition_links"]] == [
        (2, "morning"), (1, "edition"), (3, "supplement"),
    ]
    supplement = client.get(f"/api/briefings/{DAY}?version=3").json()["edition"]
    assert supplement["published_at"] == "2026-11-18T14:06:00Z"
    assert supplement["version"] == 3 and not supplement["morning"]

    article = "## Hintergrund\n\nEin redaktioneller Nachtrag mit Quellen."
    special = db.publish(Edition(
        date=DAY, cutoff=CLOCK, job_id="special-report", quality="complete", headline="Der Abverkauf",
        items=[ReportItem(kind="assessment", text="Wochenrückblick", evidence_ids=[])],
        evidence=[], article_markdown=article,
    ))
    response = client.get(f"/api/briefings/{DAY}?version={special.version}").json()
    assert response["edition"]["article_markdown"] == article
    assert response["edition_links"][-1]["title"] == "Sonderausgabe"
    assert response["edition_links"][-1]["kind"] == "supplement"
    assert client.get(f"/api/briefings/{DAY}").json()["edition"]["version"] == 2
    store.catalog.cache_clear()


def test_special_report_serves_only_its_assets(monkeypatch, tmp_path):
    from web.backend import main

    monkeypatch.setattr(main, "REPORTS_DIR", tmp_path)
    directory = tmp_path / DAY / "sonderausgabe"
    directory.mkdir(parents=True)
    (directory / "report.html").write_text("<h1>Sonderausgabe</h1>")
    other_file = tmp_path / "other.txt"
    other_file.write_text("private")
    (directory / "other.txt").symlink_to(other_file)
    client = TestClient(app)
    base = f"/report-assets/{DAY}/sonderausgabe"
    response = client.get(f"{base}/report.html")
    assert response.status_code == 200
    assert "Sonderausgabe" in response.text
    assert "default-src 'none'" in response.headers["Content-Security-Policy"]
    assert client.get(f"{base}/other.txt").status_code == 404


def test_editorial_input_keeps_complete_transcript_and_prefers_corrections_when_bounded(monkeypatch, tmp_path):
    db = isolated_catalog(monkeypatch, tmp_path)
    source = video()
    db.register(DAY, [source])
    source.transcript_status = "completed"
    source.transcript_source = "captions"
    source.transcript = "Beispiel für mehrere Szenen"
    values = [
        "Erster Satz. " + "Ein weiterer Satz mit Kontext. " * 18,
        "Mittlerer Teil ohne Korrekturen. " * 16,
        "Letzte Korrektur. Der zuvor genannte Wert galt für den Vortag. " + "Weitere Angaben. " * 14,
    ]
    db.save_transcript(source, [
        TranscriptSegment(start_seconds=index * 60, end_seconds=index * 60 + 54, text=value)
        for index, value in enumerate(values)
    ])
    excerpts = daily_report.extract_video_evidence(db, [source.video_id], CLOCK)
    assert len(excerpts) == 3
    assert all(item.excerpt == value.strip() for item, value in zip(excerpts, values))
    monkeypatch.setattr(daily_report, "MAX_TRANSCRIPT_CHARS", 1000)
    bounded = daily_report.extract_video_evidence(db, [source.video_id], CLOCK)
    assert sum(len(item.excerpt) for item in bounded) <= 1000
    assert any("Letzte Korrektur" in item.excerpt for item in bounded)
    store.catalog.cache_clear()


def test_public_youtube_feed_verifies_channel_and_uses_recent_videos():
    channel = YouTubeChannel(id="UCbta0n8i6Rljh0obO7HzG9A", name="Joseph Carlson")
    xml = f'''<feed xmlns="http://www.w3.org/2005/Atom" xmlns:yt="http://www.youtube.com/xml/schemas/2015">
      <yt:channelId>{channel.id[2:]}</yt:channelId>
      <entry><yt:channelId>{channel.id}</yt:channelId><yt:videoId>same-channel</yt:videoId>
        <published>2026-11-18T05:00:00+00:00</published><title>Newest</title></entry>
      <entry><yt:channelId>UCfCT7SSFEWyG4th9ZmaGYqQ</yt:channelId><yt:videoId>different-channel</yt:videoId>
        <published>2026-11-18T05:00:00+00:00</published><title>Different channel</title></entry>
      <entry><yt:channelId>{channel.id}</yt:channelId><yt:videoId>old</yt:videoId>
        <published>2026-11-15T05:00:00+00:00</published><title>Old</title></entry></feed>'''

    def answer(request):
        assert request.url.host == "www.youtube.com"
        assert request.url.params["channel_id"] == channel.id
        assert "authorization" not in request.headers
        return httpx.Response(200, content=xml)

    with httpx.Client(transport=httpx.MockTransport(answer)) as client:
        result = fetcher._public_feed(client, channel, CLOCK - timedelta(days=1), CLOCK, 5)
    assert [item.video_id for item in result] == ["same-channel"]
    assert result[0].channel_name == channel.name


def test_editorial_checks_retry_risky_lead_and_record_omissions(monkeypatch):
    clip = Evidence(
        id="clip", kind="video", provider="Kanal", title="Markt",
        video_id="v1", url="https://example.org", excerpt="Ein Hackerangriff wird vermutet.",
    )
    other = clip.model_copy(update={"id": "clip2", "video_id": "v2"})
    primary = clip.model_copy(update={
        "id": "confirmed", "kind": "primary", "video_id": None, "excerpt": "Neue Geschäftszahlen.",
    })
    prompts = []

    def complete(prompt, *_):
        prompts.append(prompt)
        return json.dumps({
            "headline": "Hackerangriff" if len(prompts) == 1 else "Geschäftszahlen veröffentlicht",
            "lead": {"text": "Neue Zahlen.", "evidence_ids": ["confirmed", "clip"]},
            "sections": [
                {"heading": "Analyse", "text": "Im Video heißt es …", "evidence_ids": ["clip", "clip2"]},
                {"heading": "Angriff", "text": "Hackerangriff bestätigt.", "evidence_ids": ["clip"]},
                {"heading": "Ausblick", "text": "Schätzung.", "evidence_ids": ["unknown"]},
            ],
            "market_sentiment": None, "channel_sentiment": [], "focus_stocks": [],
        })

    monkeypatch.setattr(daily_report, "_complete", complete)
    findings = []
    headline, items, _, _ = daily_report.summarize(
        AppSettings(), DAY, [clip, other, primary], cutoff=CLOCK, coverage={},
        previous_cutoff=CLOCK - timedelta(days=1), findings=findings,
    )
    assert len(prompts) == 2 and "Redaktionelle Korrektur" in prompts[1]
    assert "2026-11-17T06:00" in prompts[0] and "Fondsübergreifender Vergleich" not in prompts[0]
    assert headline == "Geschäftszahlen veröffentlicht" and len(items) == 1
    assert len(findings) == 4
    assert not daily_report.fallback_items([clip])
    assert daily_report.fallback_items([primary])


def test_market_lead_leaves_the_third_index_in_the_table():
    from agents.editorial_checks import lead_repeats_table

    known = {
        name: Evidence(id=name, title=name, kind="index", provider="Marktdaten", url="", excerpt="")
        for name in ("Nasdaq 100", "S&P 500", "DAX")
    }
    text = "Der Nasdaq 100 verlor 0,60 % und der S&P 500 gab 0,34 % nach."
    assert not lead_repeats_table(text, list(known), known)
    assert lead_repeats_table(text + " Der DAX gewann 0,15 Prozent.", list(known), known)
