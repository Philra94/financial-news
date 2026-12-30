from __future__ import annotations

from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from hashlib import sha256
from html.parser import HTMLParser
from typing import Literal, NamedTuple
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

import httpx
from pydantic import AwareDatetime, BaseModel, Field, HttpUrl, field_validator

from agents.catalog import Evidence, StockFocus, StockMention, now
from agents.paths import CONFIG_DIR
from agents.storage import model_from_json

PRIMARY_SOURCES_PATH = CONFIG_DIR / "primary-sources.json"
MAX_FEED_BYTES = 1_000_000
ATOM = {"a": "http://www.w3.org/2005/Atom"}


class PrimaryLink(BaseModel, str_strip_whitespace=True, extra="forbid"):
    provider: str = Field(min_length=1, max_length=100)
    url: HttpUrl

    @field_validator("url")
    @classmethod
    def public_https(cls, url: HttpUrl) -> HttpUrl:
        if url.scheme != "https" or url.username is not None or url.password is not None:
            raise ValueError("Primärquellen benötigen HTTPS ohne Zugangsdaten")
        return url


class PrimaryNotice(PrimaryLink):
    title: str = Field(min_length=1, max_length=250)
    summary: str = Field(min_length=1, max_length=1000)
    published_at: AwareDatetime
    lead: bool = False
    kind: Literal["primary", "analysis"] = "primary"
    focus_stocks: list[StockMention] = Field(default_factory=list, max_length=6)


class PrimarySourceSettings(BaseModel, extra="forbid"):
    feeds: list[PrimaryLink] = Field(default_factory=list, max_length=8)
    notices: list[PrimaryNotice] = Field(default_factory=list)


class PrimaryResult(NamedTuple):
    evidence: list[Evidence]
    required_lead: str | None
    message: str
    incomplete: bool = False
    stock_focus: tuple[StockFocus, ...] = ()


class _FeedText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def _clean_html(value: str, limit: int) -> str:
    parser = _FeedText()
    parser.feed(value)
    parser.close()
    return " ".join(" ".join(parser.parts).split())[:limit]


def _published(value: str) -> datetime:
    try:
        timestamp = datetime.fromisoformat(value)
    except ValueError:
        timestamp = parsedate_to_datetime(value)
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("Zeitstempel ohne Zeitzone")
    return timestamp


def _feed_notices(source: PrimaryLink, payload: bytes) -> list[PrimaryNotice]:
    if b"<!DOCTYPE" in payload.upper():
        raise ValueError("Feed enthält eine Dokumenttyp-Deklaration")
    root = ElementTree.fromstring(payload)
    if root.tag not in {"rss", "{http://www.w3.org/2005/Atom}feed"}:
        raise ValueError("Kein RSS- oder Atom-Feed")
    source_url = str(source.url)
    notices = []
    for item in root.findall("./channel/item") + root.findall("a:entry", ATOM):
        link = item.findtext("link")
        if not link:
            atom_link = next(
                (entry for entry in item.findall("a:link", ATOM)
                 if entry.get("rel", "alternate") == "alternate"),
                None,
            )
            link = atom_link.get("href") if atom_link is not None else None
        title = _clean_html(item.findtext("title") or item.findtext("a:title", "", ATOM), 250)
        summary = _clean_html(
            item.findtext("description") or item.findtext("a:summary", "", ATOM)
            or item.findtext("a:content", "", ATOM), 1000,
        )
        published = item.findtext("pubDate") or item.findtext("a:published", "", ATOM)
        if not link or not title or not published:
            continue
        try:
            url = urljoin(source_url, link)
            if urlsplit(url).hostname != source.url.host:
                continue
            notices.append(PrimaryNotice(
                provider=source.provider, url=url, title=title, summary=summary or title,
                published_at=_published(published),
            ))
        except (TypeError, ValueError, OverflowError):
            continue
    return notices


def _read_feed(client: httpx.Client, source: PrimaryLink) -> list[PrimaryNotice]:
    payload = bytearray()
    with client.stream("GET", str(source.url)) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            payload.extend(chunk)
            if len(payload) > MAX_FEED_BYTES:
                raise ValueError("Offizieller Feed ist zu groß")
    return _feed_notices(source, bytes(payload))


def collect_primary_sources(cutoff: datetime, *, lookback_hours: int) -> PrimaryResult:
    try:
        path = PRIMARY_SOURCES_PATH
        if not path.exists():
            path = path.with_name("primary-sources.default.json")
        settings = model_from_json(path, PrimarySourceSettings)
    except (OSError, ValueError):
        return PrimaryResult([], None, "Die Konfiguration der Primärquellen ist ungültig oder nicht lesbar.", True)
    if not settings or not (settings.feeds or settings.notices):
        return PrimaryResult([], None, "Es sind keine Primärquellen eingerichtet.")

    notices = list(settings.notices)
    failed = []
    if settings.feeds:
        with httpx.Client(timeout=8, follow_redirects=False) as client:
            for source in settings.feeds:
                try:
                    notices.extend(_read_feed(client, source))
                except (httpx.HTTPError, ElementTree.ParseError, ValueError):
                    failed.append(source.provider)

    start = cutoff - timedelta(hours=max(1, lookback_hours))
    observed_at = now()
    evidence = {}
    stock_focus = []
    required_lead = None
    for notice in sorted(notices, key=lambda item: (item.lead, item.published_at), reverse=True):
        if not start <= notice.published_at <= cutoff:
            continue
        url = str(notice.url)
        ref = "p-" + sha256(url.encode()).hexdigest()[:24]
        if ref in evidence:
            continue
        evidence[ref] = Evidence(
            id=ref, kind=notice.kind, title=notice.title, provider=notice.provider, url=url,
            excerpt=notice.summary, data_as_of=notice.published_at.isoformat(), observed_at=observed_at,
        )
        if notice.lead and required_lead is None:
            required_lead = ref
        stock_focus.extend(
            StockFocus(**stock.model_dump(), evidence_ids=[ref]) for stock in notice.focus_stocks
        )
        if len(evidence) >= 12:
            break

    message = f"{len(evidence)} zeitlich passende Meldungen und Analysen verfügbar."
    if failed:
        message += " Feeds nicht verfügbar: " + ", ".join(failed) + "."
    return PrimaryResult(list(evidence.values()), required_lead, message, bool(failed), tuple(stock_focus))
