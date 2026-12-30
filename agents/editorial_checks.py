"""Conservative source checks. Passing them does not establish factual accuracy."""
from __future__ import annotations

import re

from agents.catalog import Evidence

_SENSITIVE = [
    re.compile(pattern, re.I) for pattern in (
        r"hack(er|ing|ed)|gehackt|cyberangriff|cyberattack|datenleck|data breach",
        r"betrug|betrüger|fraud|bilanzfälschung",
        r"insolven|bankrott|bankrupt|chapter 11",
        r"ermittlung|anklage|angeklagt|indictment|investigation",
    )
]
_SINGLE_VIDEO = re.compile(r"\b(im|das|dem|diesem|dieses) Video\b", re.I)


def source_problem(text: str, ids: list[str], known: dict[str, Evidence]) -> str | None:
    if not ids or not set(ids) <= known.keys():
        return "Unbekannte oder fehlende Beleg-ID"
    sources = [known[key] for key in ids]
    videos = {item.video_id for item in sources if item.video_id}
    if len(videos) > 1 and _SINGLE_VIDEO.search(text):
        return "Uneindeutige Zuordnung zu mehreren Videos"
    for topic in _SENSITIVE:
        if topic.search(text) and not any(
            item.kind in ("primary", "filing") and topic.search(f"{item.title} {item.excerpt}")
            for item in sources
        ):
            return "Sensibler Sachverhalt ohne thematisch passenden Primärbeleg"
    return None


_PERCENT = re.compile(r"\d+(?:[.,]\d+)?\s*(?:%|Prozent\b)", re.I)


def lead_repeats_table(text: str, ids: list[str], known: dict[str, Evidence]) -> bool:
    indices = {known[key].instrument or known[key].title for key in ids if known[key].kind == "index"}
    return len(indices) >= 3 and len(_PERCENT.findall(text)) >= 3
