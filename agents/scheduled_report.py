from __future__ import annotations

import fcntl
import time
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel

from agents.briefing_schedule import DELIVERY_WINDOW, morning_start
from agents.catalog import catalog, now
from agents.paths import DATA_DIR
from agents.pipeline import PipelineError, enqueue_pipeline_run
from agents.storage import model_from_json, write_model

STATUS_PATH = DATA_DIR / "morning-run.json"


class MorningRunStatus(BaseModel):
    date: str
    expected_at: datetime
    started_at: datetime
    deadline_at: datetime
    status: Literal["waiting", "published", "late", "failed"] = "waiting"
    job_id: str | None = None
    version: int | None = None
    finished_at: datetime | None = None
    error: str | None = None


def read_morning_run() -> MorningRunStatus | None:
    status = model_from_json(STATUS_PATH, MorningRunStatus)
    if status and status.status == "waiting" and now() >= status.deadline_at:
        return status.model_copy(update={
            "status": "failed", "error": "Die Überwachung endete ohne bestätigte Veröffentlichung.",
        })
    return status


def monitor_morning_run(day: str, *, timeout_seconds: int = 1200) -> MorningRunStatus:
    scheduled_for = morning_start(day)
    started_at = now()
    if started_at < scheduled_for:
        raise PipelineError("Der geplante Lauf kann frühestens um 05:00 Uhr Berliner Zeit starten.")
    if timeout_seconds <= 0:
        raise ValueError("Die Wartezeit muss positiv sein.")

    lock_path = STATUS_PATH.with_suffix(".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise PipelineError("Der geplante Lauf wird bereits überwacht.") from exc

        status = MorningRunStatus(
            date=day, expected_at=scheduled_for, started_at=started_at,
            deadline_at=started_at + timedelta(seconds=timeout_seconds),
        )
        write_model(STATUS_PATH, status)
        try:
            return _wait_for_publication(status, timeout_seconds)
        except Exception as exc:
            status.status = "failed"
            status.finished_at = now()
            status.error = str(exc) if isinstance(exc, PipelineError) else f"Überwachung fehlgeschlagen ({type(exc).__name__})."
            write_model(STATUS_PATH, status)
            raise PipelineError(status.error) from exc


def _wait_for_publication(status: MorningRunStatus, timeout_seconds: int) -> MorningRunStatus:
    deadline = time.monotonic() + timeout_seconds
    db = catalog()
    job_id = enqueue_pipeline_run(status.date, scheduled=True).id
    status.job_id = job_id
    write_model(STATUS_PATH, status)

    while True:
        if time.monotonic() >= deadline:
            raise PipelineError("Innerhalb der Wartezeit wurde keine Morgenausgabe bestätigt.")
        job = db.job(job_id)
        if job is None:
            raise PipelineError("Der geplante Auftrag ist nicht mehr verfügbar.")
        if job.status == "failed":
            raise PipelineError(job.error or "Der geplante Lauf ist fehlgeschlagen.")
        if job.status == "completed":
            edition = db.edition_for_job(job_id)
            if not edition or not edition.model or not edition.headline:
                raise PipelineError("Der geplante Lauf hat kein redaktionelles Briefing veröffentlicht.")
            completed_at = edition.published_at or job.completed_at or now()
            status.status = "published" if completed_at <= status.expected_at + DELIVERY_WINDOW else "late"
            if status.status == "late":
                status.error = "Die Morgenausgabe erschien nach dem Lieferfenster bis 05:20 Uhr."
            status.version = edition.version
            status.finished_at = completed_at
            write_model(STATUS_PATH, status)
            return status

        time.sleep(min(2.0, max(0.0, deadline - time.monotonic())))
