from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException, Query

from agents.catalog import CatalogJob, VideoDetail, VideoEntry, catalog, valid_video_id
from agents.config import load_settings
from agents.pipeline import enqueue_transcript

router = APIRouter(prefix="/api/videos", tags=["videos"])
StatusFilter = Literal["pending", "queued", "running", "completed", "failed", "skipped"]


@router.get("")
def list_videos(
    channel: str | None = None,
    status: StatusFilter | None = None,
    start: date | None = None,
    end: date | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[VideoEntry]:
    if start and end and start > end:
        raise HTTPException(422, "Das Enddatum liegt vor dem Startdatum.")
    if end == date.max:
        raise HTTPException(422, "Das Enddatum liegt außerhalb des unterstützten Bereichs.")
    zone = ZoneInfo(load_settings().schedule.timezone)
    after = datetime.combine(start, time.min, zone).astimezone(UTC).isoformat() if start else None
    before = datetime.combine(end + timedelta(days=1), time.min, zone).astimezone(UTC).isoformat() if end else None
    return catalog().videos(channel=channel, status=status, start=after, end=before, limit=limit, offset=offset)


@router.get("/channels")
def get_channels() -> list[dict[str, str]]:
    return catalog().channels()


@router.get("/{video_id}")
def get_video(video_id: str, revision: Annotated[int | None, Query(ge=1)] = None) -> VideoDetail:
    result = catalog().video(video_id, revision) if valid_video_id(video_id) else None
    if result is None:
        raise HTTPException(404, "Video oder Transkriptversion fehlt.")
    return result


@router.post("/{video_id}/transcription", status_code=202)
def retry_transcription(video_id: str) -> CatalogJob:
    result = enqueue_transcript(video_id) if valid_video_id(video_id) else None
    if result is None:
        raise HTTPException(404, "Video fehlt.")
    return result
