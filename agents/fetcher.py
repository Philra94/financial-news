from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, time, timedelta
import re
from xml.etree import ElementTree
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import httpx
from googleapiclient.discovery import build

from agents.catalog import valid_video_id
from agents.models import AppSettings, SourceVideo, YouTubeChannel
from agents.paths import raw_day_dir
from agents.storage import read_json, write_json
from agents.transcriber import transcribe_source_video
from agents.youtube_channels import resolve_youtube_channel

_YOUTUBE_CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")
_FEED_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}


_DURATION_RE = re.compile(
    r"^P(?:(?P<days>\d+)D)?(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)S)?)?$"
)


def _parse_published_at(value: str) -> datetime:
    if value.endswith("Z"):
        value = value.replace("Z", "+00:00")
    return datetime.fromisoformat(value).astimezone(UTC)


def _parse_duration_seconds(value: str | None) -> int | None:
    if not value:
        return None
    match = _DURATION_RE.fullmatch(value)
    if not match:
        return None
    days = int(match.group("days") or 0)
    hours = int(match.group("hours") or 0)
    minutes = int(match.group("minutes") or 0)
    seconds = int(match.group("seconds") or 0)
    return days * 86_400 + hours * 3_600 + minutes * 60 + seconds


def _timezone(settings: AppSettings) -> ZoneInfo:
    try:
        return ZoneInfo(settings.schedule.timezone or "UTC")
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC")


def _published_window(
    settings: AppSettings, date_str: str, *, now: datetime | None = None
) -> tuple[datetime, datetime]:
    tz = _timezone(settings)
    target_date = datetime.fromisoformat(date_str).date()
    start_local = datetime.combine(target_date, time.min, tzinfo=tz)
    end_local = start_local + timedelta(days=1)

    now_utc = now or datetime.now(UTC)
    now_local = now_utc.astimezone(tz)
    if target_date == now_local.date():
        lookback_start = now_local - timedelta(hours=settings.youtube.lookback_hours)
        return lookback_start.astimezone(UTC), now_utc

    return start_local.astimezone(UTC), end_local.astimezone(UTC)


def _video_details_map(youtube: object, video_ids: list[str]) -> dict[str, dict]:
    if not video_ids:
        return {}
    response = (
        youtube.videos()
        .list(
            part="snippet,contentDetails",
            id=",".join(video_ids),
            maxResults=len(video_ids),
        )
        .execute()
    )
    return {item["id"]: item for item in response.get("items", []) if item.get("id")}


def _resolved_fetch_channel(youtube: object, channel: YouTubeChannel) -> tuple[str, str]:
    # Trust saved UC... ids first so daily runs never drift because of source input re-resolution.
    if channel.id.startswith("UC"):
        return channel.id, channel.name

    if channel.source_input:
        resolved = resolve_youtube_channel(youtube, channel.source_input)
        return resolved.id, resolved.name

    raise ValueError(
        f"Channel '{channel.name}' does not have a valid saved YouTube channel ID. "
        "Please re-check it in Settings."
    )


def _public_feed(
    client: httpx.Client, channel: YouTubeChannel, start: datetime, cutoff: datetime, limit: int,
) -> list[SourceVideo]:
    if not _YOUTUBE_CHANNEL_ID.fullmatch(channel.id):
        raise ValueError("Für den öffentlichen YouTube-Feed ist eine UC-Kanal-ID erforderlich.")
    with client.stream(
        "GET", "https://www.youtube.com/feeds/videos.xml", params={"channel_id": channel.id},
    ) as response:
        response.raise_for_status()
        payload = bytearray()
        for chunk in response.iter_bytes():
            payload.extend(chunk)
            if len(payload) > 512_000:
                raise ValueError("Der YouTube-Feed ist zu groß.")
    if b"<!DOCTYPE" in payload.upper():
        raise ValueError("Unerwarteter XML-Dokumenttyp im YouTube-Feed.")
    root = ElementTree.fromstring(payload)
    if root.tag != "{http://www.w3.org/2005/Atom}feed":
        raise ValueError("YouTube hat keinen öffentlichen Kanalfeed geliefert.")
    feed_channel = root.findtext("yt:channelId", namespaces=_FEED_NS)
    if feed_channel not in (channel.id, channel.id.removeprefix("UC")):
        raise ValueError("Die Kanal-ID des öffentlichen YouTube-Feeds stimmt nicht überein.")
    found = []
    for entry in root.findall("atom:entry", _FEED_NS):
        video_id = entry.findtext("yt:videoId", "", _FEED_NS)
        if not valid_video_id(video_id) or entry.findtext("yt:channelId", namespaces=_FEED_NS) != channel.id:
            continue
        try:
            published_at = _parse_published_at(entry.findtext("atom:published", "", _FEED_NS))
        except ValueError:
            continue
        if not start <= published_at <= cutoff:
            continue
        thumbnail = entry.find("media:group/media:thumbnail", _FEED_NS)
        found.append(SourceVideo(
            video_id=video_id, channel_id=channel.id, channel_name=channel.name,
            title=entry.findtext("atom:title", "YouTube", _FEED_NS),
            published_at=published_at, url=f"https://www.youtube.com/watch?v={video_id}",
            thumbnail_url=thumbnail.get("url") if thumbnail is not None else None,
            description=entry.findtext("media:group/media:description", "", _FEED_NS),
        ))
    return sorted(found, key=lambda video: video.published_at, reverse=True)[:max(0, limit)]


def _fetch_public_videos(
    settings: AppSettings, date_str: str, *, transcribe: bool, on_video: Callable[[SourceVideo], None] | None,
) -> list[SourceVideo]:
    start, cutoff = _published_window(settings, date_str)
    videos = []
    failures = []
    with httpx.Client(timeout=12, follow_redirects=False) as client:
        for channel in settings.youtube.channels:
            try:
                channel_videos = _public_feed(client, channel, start, cutoff, settings.youtube.max_videos_per_channel)
            except (httpx.HTTPError, TypeError, ValueError, ElementTree.ParseError):
                failures.append(channel.name)
                continue
            for video in channel_videos:
                if on_video:
                    on_video(video)
                if transcribe:
                    video = transcribe_source_video(settings, date_str, video)
                videos.append(video)
    videos.sort(key=lambda video: video.published_at, reverse=True)
    write_json(raw_day_dir(date_str) / "videos.json", [video.model_dump(mode="json") for video in videos])
    if failures:
        raise ValueError("Öffentlicher YouTube-Feed nicht verfügbar für " + ", ".join(failures))
    return videos


def fetch_latest_videos(
    settings: AppSettings, date_str: str, *, transcribe: bool = True,
    on_video: Callable[[SourceVideo], None] | None = None,
) -> list[SourceVideo]:
    day_dir = raw_day_dir(date_str)
    day_dir.mkdir(parents=True, exist_ok=True)

    if not settings.youtube.channels:
        write_json(day_dir / "videos.json", [])
        return []
    if not settings.youtube.api_key:
        return _fetch_public_videos(settings, date_str, transcribe=transcribe, on_video=on_video)

    youtube = build("youtube", "v3", developerKey=settings.youtube.api_key)
    published_after, published_before = _published_window(settings, date_str)
    videos: list[SourceVideo] = []

    for channel in settings.youtube.channels:
        channel_id, channel_name = _resolved_fetch_channel(youtube, channel)
        response = (
            youtube.search()
            .list(
                part="snippet",
                channelId=channel_id,
                order="date",
                publishedAfter=published_after.isoformat(),
                publishedBefore=published_before.isoformat(),
                maxResults=settings.youtube.max_videos_per_channel,
                type="video",
            )
            .execute()
        )
        items = response.get("items", [])
        video_ids = [item.get("id", {}).get("videoId") for item in items if item.get("id", {}).get("videoId")]
        details_by_id = _video_details_map(youtube, video_ids)

        for item in items:
            search_snippet = item.get("snippet", {})
            video_id = item.get("id", {}).get("videoId")
            if not video_id:
                continue
            detail = details_by_id.get(video_id, {})
            detail_snippet = detail.get("snippet", {})
            snippet = detail_snippet or search_snippet
            video = SourceVideo(
                video_id=video_id,
                title=snippet.get("title") or search_snippet.get("title", "Untitled video"),
                channel_id=channel_id,
                channel_name=snippet.get("channelTitle") or search_snippet.get("channelTitle") or channel_name or channel.name,
                published_at=_parse_published_at(search_snippet["publishedAt"]),
                url=f"https://www.youtube.com/watch?v={video_id}",
                thumbnail_url=((search_snippet.get("thumbnails") or {}).get("high") or {}).get("url"),
                description=snippet.get("description") or search_snippet.get("description", ""),
                duration_seconds=_parse_duration_seconds((detail.get("contentDetails") or {}).get("duration")),
                default_audio_language=snippet.get("defaultAudioLanguage") or snippet.get("defaultLanguage"),
            )
            if on_video:
                on_video(video)
            if transcribe:
                video = transcribe_source_video(settings, date_str, video)
            videos.append(video)

    videos.sort(key=lambda video: video.published_at, reverse=True)
    write_json(day_dir / "videos.json", [video.model_dump(mode="json") for video in videos])
    return videos


def load_fetched_videos(date_str: str) -> list[SourceVideo]:
    payload = read_json(raw_day_dir(date_str) / "videos.json", default=[])
    return [SourceVideo.model_validate(item) for item in payload]
