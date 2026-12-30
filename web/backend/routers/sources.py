from __future__ import annotations

from fastapi import APIRouter

from agents.catalog import catalog
from agents.config import load_settings
from agents.pipeline import worker_is_running
from agents.source_status import STATUS_PATH, source_configuration
from agents.storage import read_json

router = APIRouter(prefix="/api/sources", tags=["sources"])


@router.get("")
def get_sources() -> dict:
    settings = load_settings()
    latest = next(iter(catalog().editions()), None)
    events = {event.stage: event.message for event in latest.events} if latest else {}
    worker_status = read_json(STATUS_PATH) if worker_is_running() else None
    return {
        **(worker_status or source_configuration(settings)),
        "last_edition_date": latest.date if latest else None,
        "last_events": {key: events[key] for key in ("YouTube", "Trade Republic", "Capital IQ", "Redaktion") if key in events},
    }
