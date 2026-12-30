from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Iterator, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from agents.briefing_schedule import DELIVERY_WINDOW, morning_start, morning_target
from agents.models import PipelineJob, SourceVideo, TranscriptSegment
from agents.paths import DATA_DIR, JOBS_DIR, RAW_DIR, transcript_path, transcript_segments_path

JobKind = Literal["pipeline", "transcript"]


class CatalogJob(PipelineJob):
    kind: JobKind = "pipeline"
    target: str


class VideoEntry(BaseModel):
    video_id: str
    title: str
    channel_id: str
    channel_name: str
    published_at: datetime
    url: str
    duration_seconds: int | None
    status: str
    transcript_source: str
    transcript_language: str | None
    has_transcript: bool


class TranscriptRevision(BaseModel):
    id: int
    source: str
    language: str | None
    text: str
    segments: list[TranscriptSegment]


class VideoDetail(BaseModel):
    video: VideoEntry
    transcript: TranscriptRevision | None
    error: str | None


class DailyClose(BaseModel):
    date: date
    close: float = Field(gt=0, allow_inf_nan=False)


class Evidence(BaseModel):
    id: str
    kind: Literal["video", "primary", "analysis", "index", "quote", "fundamental", "filing"]
    provider: str
    title: str
    url: str
    excerpt: str
    observed_at: datetime | None = None
    data_as_of: str | None = None
    video_id: str | None = None
    revision_id: int | None = None
    start_seconds: float | None = None
    end_seconds: float | None = None
    instrument: str | None = None
    currency: str | None = None
    venue: str | None = None
    source_endpoint: str | None = None
    bid_at: datetime | None = None
    ask_at: datetime | None = None
    bid: float | None = None
    ask: float | None = None
    mid: float | None = None
    price_history: list[DailyClose] = Field(default_factory=list)
    session_change_percent: float | None = Field(default=None, allow_inf_nan=False)


class ReportItem(BaseModel):
    kind: Literal["assessment", "quote", "fundamental"]
    text: str
    evidence_ids: list[str]
    heading: str | None = None


class StockMention(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    ticker: str = Field(pattern=r"^[A-Z0-9][A-Z0-9.-]{0,11}$")
    name: str = Field(min_length=1, max_length=80)
    reason: str = Field(min_length=1, max_length=240)


class StockFocus(StockMention):
    evidence_ids: list[str] = Field(min_length=1, max_length=4)
    quote_id: str | None = None


class ReportChartPoint(BaseModel):
    label: str
    change: float = Field(allow_inf_nan=False)
    evidence_id: str


class ReportChart(BaseModel):
    url: str | None = None
    description: str
    evidence_ids: list[str]
    title: str | None = None
    caption: str | None = None
    points: list[ReportChartPoint] = Field(default_factory=list)


class SentimentNote(BaseModel):
    text: str
    evidence_ids: list[str] = Field(default_factory=list)


class ChannelSentiment(SentimentNote):
    channel_id: str
    channel_name: str
    video_title: str | None = None
    video_url: str | None = None
    video_published_at: datetime | None = None


class ReportSentiment(BaseModel):
    market: SentimentNote | None = None
    channels: list[ChannelSentiment] = Field(default_factory=list)


class RunEvent(BaseModel):
    at: datetime
    stage: str
    message: str


class ReportCoverage(BaseModel):
    transcripts: int
    videos: int
    quotes: int
    requested_quotes: int
    primary: int
    capital_iq: Literal["optional", "unavailable", "available", "historical"]


class Edition(BaseModel):
    date: str
    version: int = 0
    job_id: str
    cutoff: datetime
    model: str | None = None
    quality: Literal["complete", "partial"]
    items: list[ReportItem]
    filing_items: list[ReportItem] = Field(default_factory=list)
    evidence: list[Evidence]
    events: list[RunEvent] = Field(default_factory=list)
    headline: str | None = None
    article_markdown: str | None = None
    chart: ReportChart | None = None
    stock_focus: list[StockFocus] = Field(default_factory=list)
    sentiment: ReportSentiment | None = None
    coverage: ReportCoverage | None = None
    published_at: datetime | None = None
    scheduled: bool = False
    morning: bool = False


_EDITION_PRIORITY = """
    CASE
        WHEN json_extract(payload, '$.morning') = 1 THEN 0
        WHEN json_extract(payload, '$.model') IS NOT NULL
             AND json_extract(payload, '$.headline') IS NOT NULL THEN 1
        ELSE 2
    END, version ASC
"""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    video_id TEXT PRIMARY KEY,
    day TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    published_at TEXT NOT NULL,
    status TEXT NOT NULL,
    payload TEXT NOT NULL,
    latest_revision INTEGER
);
CREATE INDEX IF NOT EXISTS videos_latest ON videos(published_at DESC, video_id);
CREATE TABLE IF NOT EXISTS transcripts (
    id INTEGER PRIMARY KEY,
    video_id TEXT NOT NULL REFERENCES videos(video_id),
    digest TEXT NOT NULL,
    payload TEXT NOT NULL,
    UNIQUE(video_id, digest)
);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    target TEXT NOT NULL,
    date TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    error TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS jobs_active ON jobs(kind, target)
    WHERE status IN ('queued', 'running');
CREATE INDEX IF NOT EXISTS jobs_pending ON jobs(status, created_at);
CREATE TABLE IF NOT EXISTS editions (
    date TEXT NOT NULL,
    version INTEGER NOT NULL,
    job_id TEXT NOT NULL UNIQUE,
    payload TEXT NOT NULL,
    PRIMARY KEY(date, version)
);
CREATE TABLE IF NOT EXISTS chat_reports (
    id TEXT PRIMARY KEY,
    published_at TEXT NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    markdown TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS chat_reports_recent ON chat_reports(published_at DESC);
CREATE TABLE IF NOT EXISTS migrations (name TEXT PRIMARY KEY);
"""


def now() -> datetime:
    return datetime.now(UTC)


def read_segments(day: str, video_id: str) -> list[TranscriptSegment]:
    path = transcript_segments_path(day, video_id)
    if not path.is_file():
        return []
    return [TranscriptSegment.model_validate(row) for row in json.loads(path.read_text())]


class Catalog:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(_SCHEMA)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def import_legacy(self, raw_dir: Path, jobs_dir: Path) -> None:
        with self.write() as conn:
            if conn.execute("SELECT 1 FROM migrations WHERE name='legacy-v1'").fetchone():
                return
            for manifest in sorted(raw_dir.glob("*/videos.json")):
                day = manifest.parent.name
                try:
                    datetime.strptime(day, "%Y-%m-%d")
                    videos = json.loads(manifest.read_text())
                except (OSError, ValueError):
                    continue
                if not isinstance(videos, list):
                    continue
                for payload in videos:
                    try:
                        video = SourceVideo.model_validate(payload)
                        if not valid_video_id(video.video_id):
                            continue
                        text_file = transcript_path(day, video.video_id)
                        if not video.transcript and text_file.is_file():
                            video.transcript = text_file.read_text().strip()
                        segments = read_segments(day, video.video_id)
                    except (OSError, ValueError, TypeError):
                        continue
                    if video.transcription_error:
                        video.transcription_error = "Die frühere Transkription konnte nicht abgeschlossen werden."
                    self._register(conn, day, video)
                    if video.transcript:
                        video.transcript_status = "completed"
                        self._save_transcript(conn, video, segments)
                    elif video.transcript_status in ("failed", "skipped"):
                        row = conn.execute(
                            "SELECT latest_revision FROM videos WHERE video_id=?", (video.video_id,)
                        ).fetchone()
                        if row["latest_revision"] is None:
                            self._save_transcript(conn, video, [])
            for path in jobs_dir.glob("pipeline-*.json"):
                try:
                    job = PipelineJob.model_validate_json(path.read_text())
                    if job.id != f"pipeline-{job.date}":
                        continue
                    datetime.strptime(job.date, "%Y-%m-%d")
                except (OSError, ValueError):
                    continue
                status = "queued" if job.status == "running" else job.status
                conn.execute(
                    """INSERT OR IGNORE INTO jobs
                        (id, kind, target, date, status, created_at, started_at, completed_at, error)
                        VALUES (?, 'pipeline', ?, ?, ?, ?, ?, ?, ?)""",
                    (job.id, job.date, job.date, status, job.created_at.isoformat(),
                     iso(job.started_at), iso(job.completed_at),
                     "Der frühere Lauf ist fehlgeschlagen." if job.error else None),
                )
            conn.execute("INSERT INTO migrations (name) VALUES ('legacy-v1')")

    def _register(self, conn: sqlite3.Connection, day: str, video: SourceVideo) -> None:
        conn.execute(
            """INSERT INTO videos(video_id, day, channel_id, published_at, status, payload)
            VALUES (?, ?, ?, ?, 'pending', ?)
            ON CONFLICT(video_id) DO UPDATE SET channel_id=excluded.channel_id,
                published_at=excluded.published_at,
                payload=json_patch(videos.payload, json_object(
                    'title',json_extract(excluded.payload,'$.title'),
                    'channel_name',json_extract(excluded.payload,'$.channel_name'),
                    'published_at',json_extract(excluded.payload,'$.published_at'),
                    'url',json_extract(excluded.payload,'$.url'),
                    'duration_seconds',coalesce(
                        json_extract(excluded.payload,'$.duration_seconds'),
                        json_extract(videos.payload,'$.duration_seconds')
                    )
                ))""",
            (video.video_id, day, video.channel_id, video.published_at.astimezone(UTC).isoformat(),
             video.model_dump_json(exclude={"transcript", "transcription_error"})),
        )

    def register(self, day: str, videos: list[SourceVideo]) -> None:
        with self.write() as conn:
            for video in videos:
                if valid_video_id(video.video_id):
                    self._register(conn, day, video)

    def _save_transcript(
        self, conn: sqlite3.Connection, video: SourceVideo, segments: list[TranscriptSegment]
    ) -> None:
        revision_id = None
        if video.transcript_status == "completed" and video.transcript.strip():
            data = json.dumps({
                "text": video.transcript, "source": video.transcript_source,
                "language": video.transcript_language,
                "segments": [segment.model_dump() for segment in segments],
            }, ensure_ascii=False)
            digest = hashlib.sha256(data.encode()).hexdigest()
            conn.execute(
                "INSERT OR IGNORE INTO transcripts (video_id, digest, payload) VALUES (?, ?, ?)",
                (video.video_id, digest, data),
            )
            revision_id = conn.execute(
                "SELECT id FROM transcripts WHERE video_id=? AND digest=?", (video.video_id, digest)
            ).fetchone()["id"]
        conn.execute(
            """UPDATE videos SET status=?, payload=?, latest_revision=coalesce(?,latest_revision)
            WHERE video_id=?""",
            (video.transcript_status, video.model_dump_json(exclude={"transcript"}),
             revision_id, video.video_id),
        )

    def save_transcript(self, video: SourceVideo, segments: list[TranscriptSegment]) -> None:
        with self.write() as conn:
            self._save_transcript(conn, video, segments)

    def source_video(self, video_id: str) -> tuple[str, SourceVideo] | None:
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT day, payload FROM videos WHERE video_id=?", (video_id,)).fetchone()
        if row:
            return row["day"], SourceVideo.model_validate_json(row["payload"])
        return None

    def _entry(self, row: sqlite3.Row) -> VideoEntry:
        video = SourceVideo.model_validate_json(row["payload"])
        return VideoEntry(
            video_id=video.video_id, title=video.title, channel_id=video.channel_id,
            channel_name=video.channel_name, published_at=video.published_at, url=video.url,
            duration_seconds=video.duration_seconds, status=row["visible_status"],
            transcript_source=video.transcript_source, transcript_language=video.transcript_language,
            has_transcript=row["latest_revision"] is not None,
        )

    def videos(
        self, *, channel: str | None = None, status: str | None = None,
        start: str | None = None, end: str | None = None,
        limit: int = 50, offset: int = 0,
    ) -> list[VideoEntry]:
        conditions, params = [], []
        for expression, value in (
            ("channel_id=?", channel), ("visible_status=?", status),
            ("published_at>=?", start), ("published_at<?", end),
        ):
            if value is not None:
                conditions.append(expression)
                params.append(value)
        where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
        with closing(self.connect()) as conn:
            rows = conn.execute(
                f"""SELECT * FROM (SELECT v.*, coalesce(j.status,v.status) AS visible_status
                FROM videos v LEFT JOIN jobs j ON j.target=v.video_id AND j.kind='transcript'
                AND j.status IN ('queued','running')) {where}
                ORDER BY published_at DESC,video_id LIMIT ? OFFSET ?""",
                (*params, limit, offset),
            ).fetchall()
        return [self._entry(row) for row in rows]

    def channels(self) -> list[dict[str, str]]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                """SELECT DISTINCT channel_id, json_extract(payload, '$.channel_name') AS name
                FROM videos ORDER BY name"""
            ).fetchall()
        return [dict(row) for row in rows]

    def video(self, video_id: str, revision_id: int | None = None) -> VideoDetail | None:
        with closing(self.connect()) as conn:
            row = conn.execute(
                """SELECT v.*,coalesce(j.status,v.status) AS visible_status FROM videos v
                LEFT JOIN jobs j ON j.target=v.video_id AND j.kind='transcript'
                AND j.status IN ('queued','running') WHERE video_id=?""", (video_id,),
            ).fetchone()
            if row is None:
                return None
            revision = conn.execute(
                "SELECT id,payload FROM transcripts WHERE video_id=? AND id=?",
                (video_id, revision_id if revision_id is not None else row["latest_revision"]),
            ).fetchone()
        if revision_id is not None and revision is None:
            return None
        transcript = TranscriptRevision(id=revision["id"], **json.loads(revision["payload"])) if revision else None
        video = SourceVideo.model_validate_json(row["payload"])
        return VideoDetail(video=self._entry(row), transcript=transcript, error=video.transcription_error)

    def enqueue(self, kind: JobKind, target: str, day: str, *, scheduled: bool = False) -> CatalogJob:
        with self.write() as conn:
            existing = conn.execute(
                """SELECT * FROM jobs WHERE kind=? AND target=?
                AND (status IN ('queued','running') OR (? AND status='completed' AND EXISTS (
                    SELECT 1 FROM editions WHERE job_id=jobs.id
                    AND json_extract(editions.payload, '$.model') IS NOT NULL
                    AND json_extract(editions.payload, '$.headline') IS NOT NULL
                )))
                ORDER BY created_at DESC LIMIT 1""",
                (kind, target, scheduled),
            ).fetchone()
            if existing:
                return CatalogJob.model_validate(dict(existing))
            job = CatalogJob(id=f"{kind}-{uuid4().hex}", kind=kind, target=target, date=day, created_at=now())
            conn.execute(
                "INSERT INTO jobs(id,kind,target,date,status,created_at) VALUES (?,?,?,?,?,?)",
                (job.id, kind, target, day, job.status, job.created_at.isoformat()),
            )
            return job

    def claim(self, job_id: str | None = None) -> CatalogJob | None:
        with self.write() as conn:
            row = conn.execute(
                """SELECT * FROM jobs WHERE status='queued' AND (? IS NULL OR id=?)
                ORDER BY created_at,id LIMIT 1""", (job_id, job_id),
            ).fetchone()
            if row is None:
                return None
            started_at = now()
            conn.execute(
                "UPDATE jobs SET status='running',started_at=? WHERE id=?",
                (started_at.isoformat(), row["id"]),
            )
            return CatalogJob.model_validate(dict(row) | {"status": "running", "started_at": started_at})

    def finish(self, job: CatalogJob, error: str | None = None) -> CatalogJob:
        status = "failed" if error else "completed"
        completed_at = now()
        with self.write() as conn:
            conn.execute(
                "UPDATE jobs SET status=?,completed_at=?,error=? WHERE id=?",
                (status, completed_at.isoformat(), error, job.id),
            )
        return job.model_copy(update={"status": status, "completed_at": completed_at, "error": error})

    def recover_interrupted(self) -> None:
        with self.write() as conn:
            conn.execute("UPDATE jobs SET status='queued',started_at=NULL WHERE status='running'")
            conn.execute("UPDATE videos SET status='pending' WHERE status='running'")

    def job(self, job_id: str) -> CatalogJob | None:
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        return CatalogJob.model_validate(dict(row)) if row else None

    def jobs(self, kind: JobKind) -> list[CatalogJob]:
        with closing(self.connect()) as conn:
            rows = conn.execute("SELECT * FROM jobs WHERE kind=? ORDER BY created_at DESC", (kind,)).fetchall()
        return [CatalogJob.model_validate(dict(row)) for row in rows]

    def publish(self, edition: Edition) -> Edition:
        with self.write() as conn:
            same_job = conn.execute("SELECT payload FROM editions WHERE job_id=?", (edition.job_id,)).fetchone()
            if same_job:
                return Edition.model_validate_json(same_job["payload"])
            next_version = conn.execute(
                "SELECT coalesce(max(version),0)+1 FROM editions WHERE date=?", (edition.date,)
            ).fetchone()[0]
            published = now()
            job = conn.execute("SELECT target FROM jobs WHERE id=?", (edition.job_id,)).fetchone()
            scheduled = job is not None and job["target"] == morning_target(edition.date)
            start = morning_start(edition.date)
            morning = scheduled and bool(edition.model and edition.headline) and start <= published <= start + DELIVERY_WINDOW
            versioned = edition.model_copy(update={
                "version": next_version, "published_at": published, "scheduled": scheduled, "morning": morning,
            })
            conn.execute(
                "INSERT INTO editions(date,version,job_id,payload) VALUES (?,?,?,?)",
                (edition.date, next_version, edition.job_id, versioned.model_dump_json()),
            )
        return versioned

    def edition_for_job(self, job_id: str) -> Edition | None:
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT payload FROM editions WHERE job_id=?", (job_id,)).fetchone()
        return Edition.model_validate_json(row["payload"]) if row else None

    def edition(self, day: str, version: int | None = None) -> Edition | None:
        with closing(self.connect()) as conn:
            row = conn.execute(
                f"""SELECT payload FROM editions WHERE date=? AND (? IS NULL OR version=?)
                ORDER BY {_EDITION_PRIORITY} LIMIT 1""", (day, version, version),
            ).fetchone()
        return Edition.model_validate_json(row["payload"]) if row else None

    def previous_editions(self, day: str, *, limit: int = 7) -> list[Edition]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                f"""SELECT payload FROM (
                    SELECT date, payload, ROW_NUMBER() OVER (PARTITION BY date ORDER BY {_EDITION_PRIORITY}) AS rank
                    FROM editions WHERE date<?
                ) WHERE rank=1 ORDER BY date DESC LIMIT ?""", (day, limit),
            ).fetchall()
        return [Edition.model_validate_json(row["payload"]) for row in rows]

    def editions_for_day(self, day: str) -> list[Edition]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                f"SELECT payload FROM editions WHERE date=? ORDER BY {_EDITION_PRIORITY}", (day,),
            ).fetchall()
        return [Edition.model_validate_json(row["payload"]) for row in rows]

    def versions(self, day: str) -> list[int]:
        with closing(self.connect()) as conn:
            return [row[0] for row in conn.execute(
                "SELECT version FROM editions WHERE date=? ORDER BY version DESC", (day,),
            )]

    def editions(self) -> list[Edition]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                f"""SELECT payload FROM (
                    SELECT date, payload, ROW_NUMBER() OVER (PARTITION BY date ORDER BY {_EDITION_PRIORITY}) AS rank
                    FROM editions
                ) WHERE rank=1 ORDER BY date DESC"""
            ).fetchall()
        return [Edition.model_validate_json(row["payload"]) for row in rows]


def iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def valid_video_id(value: str) -> bool:
    return 1 <= len(value) <= 64 and all(c.isascii() and (c.isalnum() or c in "_-") for c in value)


@lru_cache(maxsize=1)
def catalog() -> Catalog:
    db = Catalog(DATA_DIR / "news.sqlite3")
    db.import_legacy(RAW_DIR, JOBS_DIR)
    return db
