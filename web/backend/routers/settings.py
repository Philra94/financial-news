from __future__ import annotations

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from agents.config import load_runtime_settings, load_settings, save_runtime_settings
from agents.google_search import search_google
from agents.models import AppSettings
from agents.youtube_channels import ChannelResolutionError, resolve_youtube_channel

router = APIRouter(prefix="/api/settings", tags=["settings"])


class ResolveChannelRequest(BaseModel):
    api_key: str
    channel_input: str


class TestGoogleSearchRequest(BaseModel):
    api_key: str = ""
    fallback_api_key: str = ""
    engine_id: str
    query: str = "financial markets"


@router.get("")
def get_settings() -> dict:
    return _public_settings(load_settings())


def _public_settings(settings: AppSettings) -> dict:
    public = settings.model_dump(mode="json")
    public["capital_iq"] = {"username": "", "password": ""}
    public["youtube"]["api_key"] = ""
    public["google_search"]["api_key"] = ""
    return public


@router.put("")
def update_settings(payload: AppSettings) -> dict:
    previous = load_runtime_settings()
    payload.capital_iq = previous.capital_iq
    payload.youtube.api_key = payload.youtube.api_key or previous.youtube.api_key
    payload.google_search.api_key = payload.google_search.api_key or previous.google_search.api_key
    save_runtime_settings(payload)
    return _public_settings(load_settings())


@router.post("/resolve-channel")
def resolve_channel(payload: ResolveChannelRequest) -> dict:
    try:
        api_key = payload.api_key or load_settings().youtube.api_key
        if not api_key:
            raise HTTPException(422, "YouTube-API-Schlüssel fehlt.")
        youtube = build("youtube", "v3", developerKey=api_key)
        resolved = resolve_youtube_channel(youtube, payload.channel_input)
    except HttpError as exc:
        raise HTTPException(502, "Der YouTube-Abruf wurde abgelehnt.") from exc
    except ChannelResolutionError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "id": resolved.id,
        "name": resolved.name,
        "source_input": resolved.source_input,
        "url": resolved.url,
    }


@router.post("/test-google-search")
def test_google_search(payload: TestGoogleSearchRequest) -> dict:
    settings = load_settings()
    settings.google_search.api_key = payload.api_key or settings.google_search.api_key
    settings.google_search.engine_id = payload.engine_id
    settings.youtube.api_key = payload.fallback_api_key or settings.youtube.api_key
    try:
        results = search_google(payload.query, settings, num_results=3)
    except HttpError as exc:
        raise HTTPException(status_code=400, detail="Der Suchanbieter hat die Anfrage abgelehnt.") from exc
    except Exception as exc:
        raise HTTPException(status_code=400, detail="Der Suchanbieter ist nicht verfügbar.") from exc
    return {
        "ok": True,
        "results": [item.model_dump(mode="json") for item in results],
    }
