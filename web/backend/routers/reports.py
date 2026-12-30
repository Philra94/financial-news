"""Read-only web routes and append-only storage for reports supplied by chat."""
from __future__ import annotations

import hashlib
from contextlib import closing
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field

from agents.catalog import catalog, now

router = APIRouter(prefix="/api/reports", tags=["reports"])


class Article(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1, max_length=160)
    summary: str = Field(min_length=1, max_length=500)
    markdown: str = Field(min_length=1, max_length=80_000)


class ArticleLink(BaseModel):
    id: str
    published_at: datetime
    title: str
    summary: str


class PublishedArticle(ArticleLink):
    markdown: str


@router.get("")
def articles(limit: Annotated[int | None, Query(ge=1, le=100)] = None) -> list[ArticleLink]:
    with closing(catalog().connect()) as conn:
        rows = conn.execute(
            "SELECT id, published_at, title, summary FROM chat_reports ORDER BY published_at DESC, id LIMIT ?",
            (limit if limit is not None else -1,),
        )
        return [ArticleLink(**row) for row in rows]


@router.get("/{report_id}")
def article(report_id: str) -> PublishedArticle:
    with closing(catalog().connect()) as conn:
        row = conn.execute("SELECT * FROM chat_reports WHERE id=?", (report_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Sonderreport nicht gefunden.")
    return PublishedArticle(**row)


def publish(content: Article) -> PublishedArticle:
    # Identical retries return the original URL and timestamp, even across midnight.
    report_id = "chat-" + hashlib.sha256(content.model_dump_json().encode()).hexdigest()[:32]
    with catalog().write() as conn:
        conn.execute(
            """INSERT INTO chat_reports(id, published_at, title, summary, markdown)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING""",
            (report_id, now().isoformat(), content.title, content.summary, content.markdown),
        )
    return article(report_id)
