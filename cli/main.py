from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import date as calendar_date, datetime
from pathlib import Path
from typing import Annotated
from zoneinfo import ZoneInfo

import typer
import uvicorn
from rich.console import Console
from rich.table import Table

from agents.analyzer import analyze_videos, load_analyses
from agents.compiler import compile_briefing
from agents.config import load_pipeline_status, load_settings, save_pipeline_status
from agents.fetcher import fetch_latest_videos, load_fetched_videos
from agents.paths import raw_day_dir, SETTINGS_PATH, ensure_directories
from agents.catalog import catalog
from agents.pipeline import (
    PipelineError, enqueue_pipeline_run, load_pipeline_job, process_next_catalog_job,
    register_videos, run_daily_pipeline, worker_is_running, worker_lock,
)
from agents.researcher import (
    enqueue_research,
    list_jobs,
    load_research_result,
    process_next_job,
    research_claim_now,
)
from agents.briefing_schedule import BERLIN
from agents.scheduled_report import monitor_morning_run
from agents.source_status import report_worker_configuration
from agents.storage import write_json
from agents.transcriber import transcribe_videos

app = typer.Typer(help="Local agentic financial news workflow.")
filings_app = typer.Typer(help="Amtliche SEC- und Kongressmeldungen abrufen.")
app.add_typer(filings_app, name="filings")
console = Console()


@filings_app.command("sync")
def sync_filings(
    source: Annotated[str, typer.Option(help="all, sec oder house")] = "all",
    house_since: Annotated[str | None, typer.Option(help="House-Archiv ab YYYY-MM-DD")] = None,
    watch: bool = False,
) -> None:
    from agents.filings_sync import sync

    if source not in ("all", "sec", "house"):
        raise typer.BadParameter("Erwartet all, sec oder house", param_hint="--source")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    sync(source, calendar_date.fromisoformat(house_since) if house_since else None, watch=watch)


@filings_app.command("seed-sec")
def seed_filings(archives: list[Path]) -> None:
    from agents.filings_sync import seed_archives

    console.print(f"{seed_archives(archives)} Manager importiert.")


@filings_app.command("import-senate")
def import_senate_filing(html: Path, url: str, person: str, filed: str) -> None:
    from agents.congress_filings import import_senate
    from agents.filings import filings_store

    number = import_senate(filings_store(), html.read_text(encoding="utf-8"), url, person, calendar_date.fromisoformat(filed))
    console.print(f"{number} Zeilen aus dem eFD-Bericht gelesen.")


def _today() -> str:
    return datetime.now(ZoneInfo(load_settings().schedule.timezone)).date().isoformat()


@app.command()
def fetch(date: str = typer.Option(None, help="Target date in YYYY-MM-DD format.")) -> None:
    ensure_directories()
    settings = load_settings()
    target_date = date or _today()
    videos = fetch_latest_videos(settings, target_date)
    register_videos(target_date, videos)
    console.print(f"Fetched {len(videos)} videos for {target_date}.")


@app.command()
def analyze(date: str = typer.Option(None, help="Target date in YYYY-MM-DD format.")) -> None:
    settings = load_settings()
    target_date = date or _today()
    videos = load_fetched_videos(target_date)
    analyses = analyze_videos(settings, videos, target_date)
    console.print(f"Analyzed {len(analyses)} videos for {target_date}.")


@app.command()
def transcribe(
    date: str = typer.Option(None, help="Target date in YYYY-MM-DD format."),
    video_id: str | None = typer.Option(None, help="Transcribe a single video ID from the fetched set."),
    force: bool = typer.Option(False, "--force", help="Ignore cached transcript artifacts and rerun transcription."),
    model: str | None = typer.Option(None, help="Override the configured faster-whisper model for this run."),
) -> None:
    settings = load_settings()
    target_date = date or _today()
    videos = load_fetched_videos(target_date)

    if video_id is not None:
        videos = [video for video in videos if video.video_id == video_id]
    if not videos:
        console.print(f"No fetched videos found for {target_date}.", style="red")
        raise typer.Exit(code=1)

    if model:
        settings.transcription.model = model

    with worker_lock():
        updated_videos = transcribe_videos(settings, target_date, videos, force=force)
        register_videos(target_date, updated_videos)
    existing_by_id = {video.video_id: video for video in load_fetched_videos(target_date)}
    for video in updated_videos:
        existing_by_id[video.video_id] = video

    persisted = sorted(existing_by_id.values(), key=lambda item: item.published_at, reverse=True)
    write_json(raw_day_dir(target_date) / "videos.json", [video.model_dump(mode="json") for video in persisted])

    completed = sum(1 for video in updated_videos if video.transcript_status == "completed")
    console.print(f"Transcribed {completed}/{len(updated_videos)} videos for {target_date}.")


@app.command("compile")
def compile_cmd(date: str = typer.Option(None, help="Target date in YYYY-MM-DD format.")) -> None:
    settings = load_settings()
    target_date = date or _today()
    analyses = load_analyses(target_date)
    markdown = compile_briefing(settings, analyses, target_date)
    console.print(f"Compiled briefing for {target_date} ({len(markdown)} chars).")


@app.command()
def run(date: str = typer.Option(None, help="Target date in YYYY-MM-DD format.")) -> None:
    settings = load_settings()
    target_date = date or _today()
    run_daily_pipeline(settings, target_date)
    console.print(f"Daily pipeline completed for {target_date}.")


@app.command()
def research(
    claim: str = typer.Option(..., "--claim", help="Claim ID to research."),
    date: str = typer.Option(..., help="Date that contains the claim."),
) -> None:
    settings = load_settings()
    result = asyncio.run(research_claim_now(settings, date, claim))
    console.print(result.markdown)


@app.command()
def worker(
    watch: bool = typer.Option(True, "--watch/--once", help="Continuously watch the jobs queue."),
    poll_interval: int = typer.Option(2, help="Polling interval in seconds."),
) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    try:
        with worker_lock():
            catalog().recover_interrupted()
            status = load_pipeline_status()
            status.active_pipeline_job_id = None
            save_pipeline_status(status)
            while True:
                settings = load_settings()
                report_worker_configuration(settings)
                job = process_next_catalog_job(settings)
                if job is None:
                    job = asyncio.run(process_next_job(settings))
                if not watch:
                    return
                if job is None:
                    time.sleep(poll_interval)
    except PipelineError as exc:
        console.print(str(exc), style="red")
        raise typer.Exit(1) from exc


@app.command()
def serve(host: str = "0.0.0.0", port: int = 8080) -> None:
    uvicorn.run("web.backend.main:app", host=host, port=port, reload=False)


@app.command()
def status() -> None:
    pipeline_status = load_pipeline_status()
    table = Table(title="Financial News Status")
    table.add_column("Item")
    table.add_column("Value")
    table.add_row("Last run date", pipeline_status.last_run_date or "-")
    table.add_row("Last run at", pipeline_status.last_run_at.isoformat() if pipeline_status.last_run_at else "-")
    table.add_row("Worker running", "yes" if worker_is_running() else "no")
    table.add_row("Active manual run", pipeline_status.active_pipeline_job_id or "-")
    table.add_row("Jobs queued", str(sum(1 for job in list_jobs() if job.status == "queued")))
    console.print(table)


@app.command()
def config() -> None:
    ensure_directories()
    payload = load_settings().model_dump(mode="json")
    console.print_json(data=payload)


@app.command("queue")
def queue_job(
    claim: str = typer.Option(..., "--claim", help="Claim ID to queue."),
    date: str = typer.Option(..., help="Date that contains the claim."),
) -> None:
    settings = load_settings()
    job = enqueue_research(settings, date, claim)
    console.print(f"Queued research job {job.claim_id}.")


@app.command("result")
def result_cmd(
    claim: str = typer.Option(..., "--claim", help="Claim ID to inspect."),
    date: str = typer.Option(..., help="Date that contains the claim."),
) -> None:
    result = load_research_result(date, claim)
    if result is None:
        console.print(f"No research result found for {claim} on {date}.", style="red")
        raise typer.Exit(code=1)
    console.print(result.markdown)


@app.command("run-queue")
def queue_pipeline_run(
    date: str = typer.Option(None, help="Date to run in YYYY-MM-DD format."),
    scheduled: bool = typer.Option(False, help="Reuse an already successful run for this day."),
) -> None:
    target_date = date or _today()
    job = enqueue_pipeline_run(target_date, scheduled=scheduled)
    console.print(f"Queued pipeline run {job.id}.")


@app.command("run-scheduled")
def run_scheduled(
    date: str = typer.Option(None, help="Berichtstag in Berliner Zeit."),
    timeout: int = typer.Option(1200, min=1, help="Maximale Wartezeit in Sekunden."),
) -> None:
    target = date or datetime.now(BERLIN).date().isoformat()
    try:
        result = monitor_morning_run(target, timeout_seconds=timeout)
    except (PipelineError, ValueError) as exc:
        console.print(str(exc), style="red")
        raise typer.Exit(1) from exc
    console.print(f"Morgenausgabe {result.date} · Version {result.version} veröffentlicht.")
    if result.status == "late":
        console.print(result.error, style="yellow")
        raise typer.Exit(1)


@app.command("run-result")
def pipeline_result(job_id: str = typer.Option(..., "--job-id", help="Pipeline job ID to inspect.")) -> None:
    job = load_pipeline_job(job_id)
    if job is None:
        console.print(f"No pipeline job found for {job_id}.", style="red")
        raise typer.Exit(code=1)
    console.print_json(data=job.model_dump(mode="json"))


if __name__ == "__main__":
    app()
