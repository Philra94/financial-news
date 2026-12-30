from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from agents.catalog import Edition, catalog
from agents.models import BriefingIndexItem, Claim, DailyClaimsManifest
from agents.paths import (
    REPORTS_DIR, briefing_english_path, briefing_german_path,
    briefing_metadata_path, briefing_path, claims_manifest_path,
)
from agents.storage import model_from_json, read_text

router = APIRouter(prefix="/api/briefings", tags=["briefings"])


class EditionLink(BaseModel):
    version: int
    time: datetime
    kind: Literal["morning", "edition", "supplement"]
    title: str | None = None


class BriefingDocument(BaseModel):
    date: str
    markdown: str = ""
    markdowns: dict[str, str] = Field(default_factory=dict)
    default_language: str = "de"
    available_languages: list[str] = Field(default_factory=lambda: ["de"])
    metadata: BriefingIndexItem | None = None
    claims: list[Claim] = Field(default_factory=list)
    edition: Edition | None = None
    versions: list[int] = Field(default_factory=list)
    edition_links: list[EditionLink] = Field(default_factory=list)
    has_legacy: bool = False


def _legacy_days() -> list[str]:
    if not REPORTS_DIR.exists():
        return []
    return [path.name for path in REPORTS_DIR.iterdir() if path.is_dir() and _legacy_document(path)]


def _legacy_document(path: Path) -> bool:
    try:
        return date.fromisoformat(path.name).isoformat() == path.name and briefing_path(path.name).is_file()
    except ValueError:
        return False


def _index(edition: Edition) -> BriefingIndexItem:
    return BriefingIndexItem(
        date=edition.date, title=edition.headline or "Daily Report",
        summary=(edition.items or edition.filing_items)[0].text,
        source_count=len(edition.evidence), updated_at=edition.cutoff,
        quality="full" if edition.quality == "complete" else "fallback",
    )


@router.get("")
def list_briefings() -> list[BriefingIndexItem]:
    items = {edition.date: _index(edition) for edition in catalog().editions()}
    for day in _legacy_days():
        if day not in items:
            metadata = model_from_json(briefing_metadata_path(day), BriefingIndexItem)
            if metadata:
                items[day] = metadata
    return [items[day] for day in sorted(items, reverse=True)]


@router.get("/latest")
def latest_briefing() -> BriefingDocument:
    dates = _legacy_days() + [edition.date for edition in catalog().editions()]
    if not dates:
        raise HTTPException(404, "Es wurde noch kein Daily Report veröffentlicht.")
    return get_briefing(date.fromisoformat(max(dates)))


@router.get("/{day}")
def get_briefing(day: date, version: Annotated[int | None, Query(ge=0)] = None) -> BriefingDocument:
    key = day.isoformat()
    db = catalog()
    has_legacy = _legacy_document(REPORTS_DIR / key)
    collected = db.editions_for_day(key)
    versions = sorted((item.version for item in collected), reverse=True)
    edition_links = []
    if collected:
        preferred = collected[0]
        for item in collected:
            kind = "morning" if item.morning else (
                "supplement" if item.scheduled or item.version > preferred.version else "edition"
            )
            edition_links.append(EditionLink(
                version=item.version, time=item.published_at or item.cutoff, kind=kind,
                title="Sonderausgabe" if item.article_markdown else None,
            ))
    edition = next((item for item in collected if version is None or item.version == version), None)
    if edition:
        return BriefingDocument(
            date=key, metadata=_index(edition), edition=edition, versions=versions,
            edition_links=edition_links, has_legacy=has_legacy,
        )
    if not has_legacy or (version is not None and version != 0):
        raise HTTPException(404, "Die Ausgabe fehlt.")
    primary = read_text(briefing_german_path(key)) or read_text(briefing_path(key))
    english = read_text(briefing_english_path(key))
    manifest = model_from_json(claims_manifest_path(key), DailyClaimsManifest)
    markdowns = {"de": primary}
    if english:
        markdowns["en"] = english
    return BriefingDocument(
        date=key, markdown=primary, markdowns=markdowns, available_languages=list(markdowns),
        metadata=model_from_json(briefing_metadata_path(key), BriefingIndexItem),
        claims=manifest.claims if manifest else [], versions=versions, edition_links=edition_links, has_legacy=True,
    )
