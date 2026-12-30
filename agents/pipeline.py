from __future__ import annotations

import fcntl
import logging
import sqlite3
from contextlib import contextmanager
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import Iterator
from zoneinfo import ZoneInfo

from agents.briefing_schedule import morning_target
from agents.catalog import (
    CatalogJob, Edition, ReportCoverage, RunEvent, catalog, now, read_segments, valid_video_id,
)
from agents.config import load_pipeline_status, save_pipeline_status
from agents.daily_report import (
    channel_coverage, extract_video_evidence, fallback_items, find_focus_candidates, market_items, summarize,
    summarizer_model, unassessed_sentiment,
)
from agents.fetcher import fetch_latest_videos
from agents.filing_chart import filing_window_chart
from agents.filing_news import filing_news
from agents.filings import filings_store
from agents.market_indices import collect_market_indices
from agents.market_sources import capital_iq_configured, capital_iq_fundamentals, trade_republic_focus_quotes
from agents.primary_sources import collect_primary_sources
from agents.models import AppSettings, SourceVideo
from agents.paths import DATA_DIR, raw_day_dir
from agents.report_chart import edition_quote_chart, quote_comparison_evidence
from agents.storage import write_json
from agents.transcriber import accepts_transcript, transcribe_source_video

logger = logging.getLogger(__name__)


class PipelineError(RuntimeError):
    pass


def _worker_file() -> Path:
    return DATA_DIR / "worker.lock"


@contextmanager
def worker_lock() -> Iterator[None]:
    path = _worker_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise PipelineError("Der Worker läuft bereits. Neue Läufe bitte einreihen.") from exc
        yield


def worker_is_running() -> bool:
    try:
        with _worker_file().open("r") as handle:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
    except FileNotFoundError:
        return False
    except BlockingIOError:
        return True
    return False


def register_videos(day: str, videos: list[SourceVideo]) -> None:
    db = catalog()
    db.register(day, videos)
    for video in videos:
        if valid_video_id(video.video_id) and video.transcript_status != "pending":
            db.save_transcript(video, read_segments(day, video.video_id))


def transcribe_catalog_video(
    settings: AppSettings, date_str: str, video: SourceVideo, *, force: bool = False
) -> SourceVideo:
    db = catalog()
    working = video.model_copy(update={"transcript_status": "running", "transcription_error": None})
    db.save_transcript(working, [])
    try:
        result = transcribe_source_video(settings, date_str, working, force=force, keep_segments=True)
        segments = read_segments(date_str, video.video_id) if result.transcript_status == "completed" else []
    except Exception as exc:
        logger.warning("Transkription fehlgeschlagen (%s)", type(exc).__name__)
        result = working.model_copy(update={"transcript_status": "failed", "transcript": "", "transcript_source": "none"})
        segments = []
    if result.transcript_status == "failed":
        failure_messages = {
            "captions_only": "YouTube-Untertitel waren nicht verfügbar.",
            "captions_then_local": "Transkription fehlgeschlagen. Untertitel, Audiozugriff und Worker prüfen.",
            "local_only": "Whisper-Transkription fehlgeschlagen. Audiozugriff und Worker prüfen.",
        }
        result.transcription_error = failure_messages[settings.transcription.backend]
    db.save_transcript(result, segments)
    return result


def enqueue_pipeline_run(date_str: str, *, scheduled: bool = False) -> CatalogJob:
    day = date.fromisoformat(date_str).isoformat()
    target = morning_target(day) if scheduled else day
    return catalog().enqueue("pipeline", target, day, scheduled=scheduled)


def enqueue_transcript(video_id: str) -> CatalogJob | None:
    db = catalog()
    source = db.source_video(video_id)
    if source is None:
        return None
    return db.enqueue("transcript", video_id, source[0])


def load_pipeline_job(job_id: str) -> CatalogJob | None:
    job = catalog().job(job_id)
    return job if job and job.kind == "pipeline" else None


def list_pipeline_jobs() -> list[CatalogJob]:
    return catalog().jobs("pipeline")


def run_daily_pipeline(settings: AppSettings, date_str: str, *, job: CatalogJob | None = None) -> Edition:
    if job is None:
        with worker_lock():
            db = catalog()
            db.recover_interrupted()
            job = db.claim(enqueue_pipeline_run(date_str).id)
            if job is None:
                raise PipelineError("Der Lauf konnte nicht gestartet werden.")
            _execute(settings, job)
            completed = db.job(job.id)
            if completed and completed.error:
                raise PipelineError(completed.error)
            edition = db.edition_for_job(job.id)
            if edition is None:
                raise PipelineError("Es wurde keine Ausgabe veröffentlicht.")
            return edition

    db = catalog()
    existing = db.edition_for_job(job.id)
    if existing is not None:
        return existing
    day = date.fromisoformat(date_str)
    zone = ZoneInfo(settings.schedule.timezone)
    clock = now()
    today = clock.astimezone(zone).date()
    if day > today:
        raise PipelineError("Für ein zukünftiges Datum kann kein Daily Report erstellt werden.")
    cutoff = min(clock, datetime.combine(day, time.max, tzinfo=zone).astimezone(UTC))
    events = []
    partial = False

    def note(stage: str, message: str, *, at: datetime | None = None) -> None:
        events.append(RunEvent(at=at or now(), stage=stage, message=message))
        logger.info("%s · %s", stage, message)

    by_id: dict[str, SourceVideo] = {}

    def discover(video: SourceVideo) -> None:
        if valid_video_id(video.video_id):
            by_id[video.video_id] = video
            db.register(date_str, [video])

    if not settings.youtube.channels:
        note("YouTube", "Es sind keine YouTube-Kanäle eingerichtet.")
        partial = True
    else:
        if not settings.youtube.api_key:
            note("YouTube", "Videos werden aus öffentlichen YouTube-Kanalfeeds übernommen.")
        try:
            for video in fetch_latest_videos(settings, date_str, transcribe=False, on_video=discover):
                if video.video_id not in by_id:
                    discover(video)
        except Exception as exc:
            logger.warning("YouTube-Abruf fehlgeschlagen (%s)", type(exc).__name__)
            note("YouTube", "Der Videoabruf ist fehlgeschlagen.")
            partial = True
    videos = list(by_id.values())
    note("Videoarchiv", f"{len(videos)} Videos für den Berichtstag erfasst.")

    transcribed = []
    for video in videos:
        detail = db.video(video.video_id)
        if detail and detail.transcript and accepts_transcript(settings, detail.transcript.source):
            video = video.model_copy(update={
                "transcript_status": "completed", "transcript": detail.transcript.text,
                "transcript_source": detail.transcript.source, "transcript_language": detail.transcript.language,
            })
        else:
            video = transcribe_catalog_video(settings, date_str, video)
        transcribed.append(video)
        if video.transcript_status != "completed":
            note("Transkription", f"Ausgelassen: {video.title}. {video.transcription_error or 'Transkript fehlt.'}")
            partial = True
    if videos:
        write_json(raw_day_dir(date_str) / "videos.json", [video.model_dump(mode="json") for video in transcribed])
    finished = sum(video.transcript_status == "completed" for video in transcribed)
    note("Transkription", f"{finished} von {len(videos)} Transkripten verfügbar.")
    completed = [video.video_id for video in transcribed if video.transcript_status == "completed"]
    if day == today:
        cutoff = now()
    video_evidence = extract_video_evidence(db, completed, cutoff)
    coverage = channel_coverage(settings.youtube.channels, videos, cutoff)
    sentiment = unassessed_sentiment(coverage, video_evidence)

    primary = collect_primary_sources(cutoff, lookback_hours=settings.youtube.lookback_hours)
    note("Primärquellen", primary.message)
    partial = partial or primary.incomplete
    indices = collect_market_indices(day)
    note("Leitindizes", indices.message)
    partial = partial or indices.incomplete

    previous_days = db.previous_editions(date_str, limit=7)
    previous = db.editions_for_day(date_str) + previous_days
    previous_cutoff = max(
        (item.cutoff for item in previous if item.cutoff < cutoff and item.model and not item.article_markdown),
        default=None,
    )
    filing_items = []
    filing_sources = []
    try:
        store = filings_store()
        filing_cutoff = now() if day == today else cutoff
        earlier = []
        for previous_day in [date_str] + [edition.date for edition in previous_days]:
            for edition in db.editions_for_day(previous_day):
                earlier.extend(event.at for event in edition.events if event.stage == "Filings-Stichtag")
                if any(event.stage == "Filings" and "Meldungen für diese Ausgabe." in event.message
                       for event in edition.events):
                    earlier.append(edition.cutoff)
        start = max((stamp for stamp in earlier if stamp <= filing_cutoff), default=filing_cutoff - timedelta(days=2))
        filing_items, filing_sources = filing_news(store, start, filing_cutoff)
        sources = store.overview().sources
        status = " · ".join(f"{item.name.upper()} {item.detail}" for item in sources)
        note("Filings-Stichtag", f"{len(filing_items)} Meldungen seit {start.astimezone(zone):%d.%m.%Y %H:%M}. {status}",
             at=filing_cutoff)
        partial = partial or any(item.status != "ready" for item in sources)
    except (sqlite3.Error, OSError, ValueError) as exc:
        logger.warning("Filings für die Ausgabe nicht verfügbar: %s", exc)
        note("Filings", "Die Meldungsdatenbank konnte nicht gelesen werden.")
        partial = True

    selected_stocks = {}
    for stock in primary.stock_focus:
        selected_stocks.setdefault(stock.ticker, stock)
    curated_stocks = list(selected_stocks.values())[:6]
    focus_candidates = curated_stocks.copy()
    if day == today:
        try:
            focus_candidates.extend(find_focus_candidates(
                settings, primary.evidence + video_evidence + filing_sources, curated_stocks,
            ))
        except Exception as exc:
            logger.warning("Vorrecherche der Fokuswerte fehlgeschlagen (%s)", type(exc).__name__)
            note("Fokuswerte", "Die automatische Vorauswahl ist ausgefallen. Es bleiben die belegten redaktionellen Vorgaben.")
            partial = True

    quotes = {}
    fundamental_evidence = []
    capital_iq = "historical"
    if day == today:
        if focus_candidates:
            quotes = trade_republic_focus_quotes(focus_candidates, settings.watchlist.stocks)
        note("Trade Republic", f"{len(quotes)} von {len(focus_candidates)} vorgemerkten Aktien mit LSX-Kursbeleg.")
        fundamentals = capital_iq_fundamentals(settings.watchlist.stocks, day)
        note("Capital IQ", fundamentals.message)
        fundamental_evidence = fundamentals.evidence
        needs_fundamentals = capital_iq_configured() and any(
            stock.capital_iq_id.strip() for stock in settings.watchlist.stocks
        )
        capital_iq = "optional"
        if needs_fundamentals:
            capital_iq = "unavailable" if fundamentals.incomplete else "available"
        partial = partial or (needs_fundamentals and fundamentals.incomplete)
        cutoff = max([now()] + [quote.observed_at for quote in quotes.values() if quote.observed_at])
        quotes = quote_comparison_evidence(quotes, cutoff)
    else:
        note("Marktdaten", "Aktuelle Abrufe für die historische Ausgabe ausgelassen.")
        partial = True

    quote_evidence = list({quote.id: quote for quote in quotes.values()}.values())
    chart_sources = []
    chart = None
    if filing_sources and quotes:
        try:
            filing_chart = filing_window_chart(date_str, filing_sources, quotes)
            if filing_chart:
                chart, price_source = filing_chart
                chart_sources.append(price_source)
        except OSError as exc:
            logger.warning("Filing-Chart konnte nicht gespeichert werden: %s", exc)
        if chart is None:
            note("Charts", "Kein Filing-Zeitfenster mit eindeutig zugeordneter und vollständiger Kursreihe.")
    if chart is None and quote_evidence:
        chart = edition_quote_chart(quote_evidence, cutoff)
    if chart:
        note("Charts", f"{chart.title} für die Ausgabe vorbereitet.")
    editorial_evidence = (
        primary.evidence + indices.evidence + video_evidence + quote_evidence
        + fundamental_evidence + filing_sources + chart_sources
    )
    items = []
    suggested_stocks = []
    headline = None
    actual_model = None
    if editorial_evidence:
        findings = []
        try:
            headline, items, sentiment, suggested_stocks = summarize(
                settings, date_str, editorial_evidence, cutoff=cutoff.astimezone(zone),
                coverage=coverage, required_lead=primary.required_lead,
                focus_candidates=focus_candidates if day == today else None, chart=chart,
                previous_cutoff=previous_cutoff.astimezone(zone) if previous_cutoff else None,
                findings=findings,
                source_status=[f"{event.stage} · {event.message}" for event in events],
            )
        except Exception as exc:
            logger.warning("Summarizer fehlgeschlagen (%s)", type(exc).__name__)
        for finding in findings:
            note("Belegprüfung", finding)
        partial = partial or bool(findings)
        if items:
            actual_model = summarizer_model(settings)
            note("Redaktion", f"Morgenbriefing mit {len(items)} belegten Absätzen und {actual_model} erstellt.")
        else:
            items = fallback_items(primary.evidence + indices.evidence + video_evidence)
            note("Redaktion", "Zusammenfassung nicht verfügbar. Originalauszüge sind gekennzeichnet.")
    for stock in suggested_stocks:
        selected_stocks.setdefault(stock.ticker, stock)
    stock_focus = [
        stock.model_copy(update={"quote_id": quotes[stock.ticker].id}) if stock.ticker in quotes else stock
        for stock in list(selected_stocks.values())[:6]
    ]
    published_quotes = sum(stock.ticker in quotes for stock in stock_focus)
    partial = partial or headline is None or (day == today and published_quotes < len(stock_focus))
    items.extend(market_items(fundamental_evidence))
    used_ids = {evidence_id for item in items + filing_items for evidence_id in item.evidence_ids}
    if sentiment.market:
        used_ids.update(sentiment.market.evidence_ids)
    used_ids.update(evidence_id for channel in sentiment.channels for evidence_id in channel.evidence_ids)
    used_ids.update(evidence_id for stock in stock_focus for evidence_id in stock.evidence_ids)
    if chart:
        used_ids.update(chart.evidence_ids)
    evidence = [
        item for item in primary.evidence + video_evidence + fundamental_evidence if item.id in used_ids
    ] + indices.evidence + quote_evidence + filing_sources + chart_sources
    if not (items or filing_items):
        raise PipelineError("Es wurden keine veröffentlichbaren Belege gefunden. Quellen und Zugang prüfen.")
    note("Veröffentlichung", "Ausgabe mit Quellenprotokoll gespeichert.")
    return db.publish(Edition(
        date=date_str, job_id=job.id, cutoff=cutoff, model=actual_model,
        quality="partial" if partial else "complete", items=items, filing_items=filing_items,
        evidence=evidence, events=events,
        headline=headline, chart=chart, stock_focus=stock_focus, sentiment=sentiment,
        coverage=ReportCoverage(
            transcripts=finished, videos=len(videos), quotes=published_quotes,
            requested_quotes=len(stock_focus) if day == today else 0,
            primary=sum(item.kind == "primary" for item in primary.evidence), capital_iq=capital_iq,
        ),
    ))


def _execute(settings: AppSettings, job: CatalogJob) -> CatalogJob:
    db = catalog()
    status = load_pipeline_status()
    if job.kind == "pipeline":
        status.active_pipeline_job_id = job.id
        save_pipeline_status(status)
    error = None
    try:
        if job.kind == "pipeline":
            run_daily_pipeline(settings, job.date, job=job)
        else:
            source = db.source_video(job.target)
            if source is None:
                raise PipelineError("Video für die Transkription fehlt.")
            original_day, video = source
            result = transcribe_catalog_video(settings, original_day, video, force=True)
            if result.transcript_status != "completed":
                raise PipelineError(result.transcription_error or "Transkription konnte nicht erstellt werden.")
    except PipelineError as exc:
        error = str(exc)
    except Exception as exc:
        logger.warning("Job %s fehlgeschlagen (%s)", job.id, type(exc).__name__)
        error = "Der Auftrag konnte nicht abgeschlossen werden. Worker-Protokoll prüfen."
    result = db.finish(job, error)
    if job.kind == "pipeline":
        status = load_pipeline_status()
        status.active_pipeline_job_id = None
        status.last_error = error
        if error is None:
            status.last_run_at = now()
            status.last_run_date = job.date
        save_pipeline_status(status)
    return result


def process_next_catalog_job(settings: AppSettings) -> CatalogJob | None:
    job = catalog().claim()
    return _execute(settings, job) if job else None
