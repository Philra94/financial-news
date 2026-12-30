from __future__ import annotations

import hashlib
import re
from datetime import UTC, datetime


TICKER_PATTERN = re.compile(r"\b[A-Z]{2,5}\b")
FENCED_BLOCK_PATTERN = re.compile(r"^```(?:markdown|md|mdx)?\s*\n(?P<body>.*)\n```\s*$", re.DOTALL)
COMMON_NON_TICKER_TOKENS = {
    "ABOUT",
    "AFTER",
    "AGAIN",
    "AHEAD",
    "ALONG",
    "ALSO",
    "AMONG",
    "AND",
    "ARE",
    "ARMS",
    "ARPA",
    "ASIA",
    "BACK",
    "BANK",
    "BEEN",
    "BEFORE",
    "BEING",
    "BELOW",
    "BROAD",
    "BUILD",
    "BUILT",
    "CALLS",
    "CAME",
    "CAN",
    "CASE",
    "CASH",
    "CLOSE",
    "COULD",
    "DATA",
    "DOWN",
    "DRAFT",
    "EACH",
    "EARLY",
    "EAST",
    "EDGE",
    "ELSE",
    "ENDS",
    "EURO",
    "EVERY",
    "FEELS",
    "FINAL",
    "FIRST",
    "FOCUS",
    "FROM",
    "FUND",
    "GIVEN",
    "GOING",
    "GREAT",
    "GROSS",
    "GROUP",
    "GROWN",
    "GUIDE",
    "HAVE",
    "HEADS",
    "HELP",
    "HERE",
    "HIGH",
    "HOLD",
    "HOMES",
    "HOST",
    "IDEAS",
    "IM",
    "IN",
    "INTO",
    "IRAN",
    "IS",
    "ITEMS",
    "JOIN",
    "JUST",
    "KEEP",
    "LESS",
    "LIKE",
    "LOOK",
    "LOOKS",
    "LOSS",
    "LOSE",
    "MADE",
    "MANY",
    "MARKET",
    "MAY",
    "MORE",
    "MOST",
    "MOVE",
    "MUCH",
    "NEAR",
    "NEED",
    "NEXT",
    "NEWS",
    "ONLY",
    "OVER",
    "PART",
    "PAST",
    "REAL",
    "SAID",
    "SHARE",
    "SHIFT",
    "SOME",
    "STILL",
    "STAY",
    "SUCH",
    "TAKE",
    "TEAM",
    "TECH",
    "THAN",
    "THAT",
    "THE",
    "THEME",
    "THESE",
    "THIS",
    "THOSE",
    "TIME",
    "TODAY",
    "TONE",
    "TRUMP",
    "UNDER",
    "VERY",
    "VIEW",
    "WANT",
    "WEEK",
    "WELL",
    "WERE",
    "WHAT",
    "WHEN",
    "WHILE",
    "WHO",
    "WILL",
    "WITH",
    "WORK",
    "YEAR",
    "YOUR",
}


def utc_now() -> datetime:
    return datetime.now(UTC)


def claim_id_from_text(text: str) -> str:
    digest = hashlib.sha1(text.strip().encode("utf-8")).hexdigest()[:8]
    return f"claim-{digest}"


def extract_tickers(text: str) -> list[str]:
    tickers = []
    for token in TICKER_PATTERN.findall(text.upper()):
        if token not in COMMON_NON_TICKER_TOKENS and token not in tickers:
            tickers.append(token)
    return tickers[:8]


def sentence_chunks(text: str) -> list[str]:
    chunks = re.split(r"(?<=[.!?])\s+", text.strip())
    return [chunk.strip() for chunk in chunks if chunk.strip()]


def unwrap_markdown_response(text: str) -> str:
    cleaned = text.strip()
    match = FENCED_BLOCK_PATTERN.match(cleaned)
    if match:
        return match.group("body").strip()
    return cleaned
