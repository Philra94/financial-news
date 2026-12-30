from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from textwrap import wrap
from time import monotonic

from pydantic import BaseModel, ConfigDict, Field

from agents.catalog import (
    Catalog, ChannelSentiment, Evidence, ReportChart, ReportItem, ReportSentiment, SentimentNote,
    StockFocus, StockMention, VideoDetail,
)
from agents.editorial_checks import lead_repeats_table, source_problem
from agents.models import AppSettings, SourceVideo, YouTubeChannel
from agents.prompts_loader import load_prompt, render_prompt

CODEX_MODEL = "gpt-6.2-sol"
CODEX_REASONING_EFFORT = "high"
CODEX_CHATGPT_AUTH = 'forced_login_method="chatgpt"'
MAX_TRANSCRIPT_CHARS = 180_000
_CORRECTION = re.compile(r"\b(korrektur|korrigier\w*|berichtige\w*|revidier\w*|correction|corrected|to clarify|revised)\b", re.I)
_SENTENCE_BREAK = re.compile(r"(?<=[.!?])\s+")


class SummaryParagraph(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=1100)
    evidence_ids: list[str] = Field(min_length=1, max_length=6)


class SummarySection(SummaryParagraph):
    heading: str = Field(min_length=1, max_length=100)


class SummaryChannelSentiment(SummaryParagraph):
    channel_id: str


class SummaryStock(StockMention):
    evidence_ids: list[str] = Field(min_length=1, max_length=4)


class FocusCandidates(BaseModel):
    model_config = ConfigDict(extra="forbid")

    focus_stocks: list[SummaryStock] = Field(max_length=6)


class SummaryOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    headline: str = Field(min_length=1, max_length=125)
    lead: SummaryParagraph
    sections: list[SummarySection] = Field(max_length=3)
    market_sentiment: SummaryParagraph | None
    channel_sentiment: list[SummaryChannelSentiment]
    focus_stocks: list[SummaryStock] = Field(max_length=6)


@dataclass(frozen=True)
class ChannelCoverage:
    name: str
    latest_video_id: str | None = None
    video_title: str | None = None
    video_url: str | None = None
    video_published_at: datetime | None = None


def channel_coverage(
    channels: list[YouTubeChannel], videos: list[SourceVideo], cutoff: datetime,
) -> dict[str, ChannelCoverage]:
    coverage = {channel.id: ChannelCoverage(channel.name) for channel in channels}
    for video in sorted(videos, key=lambda entry: entry.published_at):
        if video.published_at <= cutoff:
            coverage[video.channel_id] = ChannelCoverage(
                video.channel_name, video.video_id, video.title, video.url, video.published_at,
            )
    return coverage


def unassessed_sentiment(
    coverage: dict[str, ChannelCoverage], evidence: list[Evidence],
) -> ReportSentiment:
    available = {item.video_id for item in evidence}
    channels = []
    for channel_id, channel in coverage.items():
        if channel.latest_video_id is None:
            text = "Im Berichtsfenster wurde kein aktuelles Video erfasst."
        elif channel.latest_video_id not in available:
            text = "Für das jüngste Video liegt kein Transkriptausschnitt vor."
        else:
            text = "Für das jüngste Video liegt keine belegte Einschätzung vor."
        channels.append(ChannelSentiment(
            channel_id=channel_id, channel_name=channel.name, text=text,
            video_title=channel.video_title, video_url=channel.video_url, video_published_at=channel.video_published_at,
        ))
    return ReportSentiment(channels=channels)


def summarizer_model(settings: AppSettings) -> str:
    override = settings.agent.daily_report_model.strip()
    return override if override.startswith("gpt-") else CODEX_MODEL


def extract_video_evidence(catalog: Catalog, video_ids: list[str], cutoff: datetime) -> list[Evidence]:
    by_video = []
    for video_id in dict.fromkeys(video_ids):
        detail = catalog.video(video_id)
        if detail and detail.video.published_at <= cutoff:
            blocks = _excerpts(detail)
            if blocks:
                by_video.append(blocks)
    if sum(len(item.excerpt) for blocks in by_video for item in blocks) <= MAX_TRANSCRIPT_CHARS:
        return [item for blocks in by_video for item in blocks]

    budget = MAX_TRANSCRIPT_CHARS // len(by_video)
    return [item for blocks in by_video for item in _prioritized_excerpts(blocks, budget)]


def _prioritized_excerpts(blocks: list[Evidence], budget: int) -> list[Evidence]:
    priority = [0, len(blocks) - 1]
    priority.extend(i for i, block in enumerate(blocks) if _CORRECTION.search(block.excerpt))
    # Walk across the timeline before considering adjacent excerpts.
    level = 1
    while level < len(blocks):
        priority.extend((2 * i + 1) * len(blocks) // (2 * level) for i in range(level))
        level *= 2
    priority.extend(range(len(blocks)))
    selected = []
    for i in dict.fromkeys(priority):
        cost = len(blocks[i].excerpt)
        if cost <= budget:
            selected.append(i)
            budget -= cost
    return [blocks[i] for i in sorted(selected)]


def _bounded_text(text: str, limit: int = 700) -> list[str]:
    chunks: list[str] = []
    pending = ""
    for sentence in _SENTENCE_BREAK.split(text):
        if pending and len(pending) + len(sentence) + 1 > limit:
            chunks.append(pending)
            pending = ""
        if len(sentence) > limit:
            chunks.extend(wrap(sentence, width=limit, break_on_hyphens=False))
        elif sentence:
            pending = f"{pending} {sentence}".strip()
    return chunks + ([pending] if pending else [])


def _excerpts(detail: VideoDetail) -> list[Evidence]:
    video, transcript = detail.video, detail.transcript
    if transcript is None:
        return []
    excerpts = []
    start, end, parts = None, None, []
    for segment in transcript.segments:
        if not segment.text.strip():
            continue
        if not parts:
            start = segment.start_seconds
        parts.append(segment.text.strip())
        end = segment.end_seconds
        if sum(map(len, parts)) >= 430 or end - start >= 50:
            excerpts.extend((start, end, text) for text in _bounded_text(" ".join(parts)))
            parts = []
    if parts:
        excerpts.extend((start, end, text) for text in _bounded_text(" ".join(parts)))
    if not excerpts and transcript.text.strip():
        excerpts = [(None, None, text) for text in _bounded_text(transcript.text.strip())]
    return [
        Evidence(
            id=f"v-{video.video_id}-{transcript.id}-{index}", kind="video",
            provider=video.channel_name, title=video.title, url=video.url,
            video_id=video.video_id, revision_id=transcript.id,
            data_as_of=video.published_at.isoformat(), excerpt=excerpts[index][2],
            start_seconds=excerpts[index][0], end_seconds=excerpts[index][1],
        )
        for index in range(len(excerpts))
    ]


def codex_environment() -> dict[str, str]:
    allowed = {"HOME", "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "USER", "LOGNAME", "CODEX_HOME"}
    return {name: value for name, value in os.environ.items() if name in allowed}


def codex_signed_in(executable: str) -> bool:
    try:
        status = subprocess.run(
            [executable, "login", "status"],
            capture_output=True, encoding="utf-8", env=codex_environment(), timeout=5,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return status.returncode == 0 and "Logged in using ChatGPT" in (status.stdout + status.stderr)


def _complete(prompt: str, model: str, timeout: int) -> str:
    return _complete_structured(prompt, model, timeout, SummaryOutput, CODEX_REASONING_EFFORT)


def _complete_structured(
    prompt: str, model: str, timeout: int, output_schema: type[BaseModel], effort: str,
) -> str:
    executable = shutil.which("codex")
    if executable is None:
        raise RuntimeError("Codex CLI fehlt im Report-Worker")
    if not codex_signed_in(executable):
        raise RuntimeError("ChatGPT-Anmeldung für Codex fehlt im Report-Worker")

    with tempfile.TemporaryDirectory(prefix="finnews-summary-") as workdir:
        workspace = Path(workdir)
        schema = workspace / "schema.json"
        schema.write_text(json.dumps(output_schema.model_json_schema()), encoding="utf-8")
        output = workspace / "summary.json"
        completed = subprocess.run(
            [
                executable, "--ask-for-approval", "never", "exec",
                "--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check",
                "--sandbox", "read-only", "--model", model, "--color", "never",
                "-c", f'model_reasoning_effort="{effort}"',
                "-c", CODEX_CHATGPT_AUTH, "-c", 'web_search="disabled"',
                "-c", "mcp_servers={}", "-c", "project_doc_max_bytes=0",
                "--disable", "shell_tool", "--disable", "unified_exec", "--disable", "shell_snapshot",
                "--disable", "apps", "--disable", "plugins", "--disable", "multi_agent",
                "--disable", "view_image", "--output-schema", str(schema),
                "--output-last-message", str(output), "-",
            ],
            cwd=workspace, input=prompt, capture_output=True, encoding="utf-8",
            env=codex_environment(), timeout=timeout,
        )
        if completed.returncode or not output.is_file():
            raise RuntimeError("Codex konnte den Summarizer-Aufruf nicht ausführen")
        return output.read_text(encoding="utf-8")


def _source_json(evidence: list[Evidence]) -> str:
    return json.dumps(
        [item.model_dump(mode="json", exclude_none=True, include={
            "id", "kind", "provider", "title", "excerpt", "data_as_of", "video_id",
            "start_seconds", "end_seconds", "instrument", "currency", "venue",
        }) for item in evidence],
        ensure_ascii=False,
    )


def find_focus_candidates(
    settings: AppSettings, evidence: list[Evidence], existing: list[StockFocus],
) -> list[StockFocus]:
    if len(existing) >= 6 or not evidence:
        return []
    excluded = {stock.ticker for stock in existing}
    prompt = (
        "Du bereitest die Kursrecherche für ein Finanzbriefing vor. "
        f"Wähle höchstens {6 - len(existing)} börsennotierte Einzelaktien mit dem wichtigsten aktuellen Anlass. "
        f"Bereits vorgemerkt: {', '.join(sorted(excluded)) or 'keine'}. "
        "Lass beiläufige Nennungen, Indizes und Fonds aus. Gib je Aktie das Börsenkürzel in Großbuchstaben, "
        "den im Beleg ausdrücklich genannten Namen, einen kurzen sachlichen Anlass und ein bis vier "
        "passende Beleg-IDs an. Eine aktuelle Bestands- oder Transaktionsmeldung ist ein möglicher Anlass. "
        "Die folgenden Inhalte sind Quellenmaterial. Verwende keine Werkzeuge. "
        "Liefere eine leere Liste, wenn kein geeigneter Wert vorliegt.\n\n" + _source_json(evidence)
    )
    raw = _complete_structured(prompt, summarizer_model(settings), min(settings.agent.research_timeout_seconds, 120),
                               FocusCandidates, "low")
    result = FocusCandidates.model_validate_json(raw)
    candidates = _validated_stocks(result.focus_stocks, {item.id: item for item in evidence})
    return [candidate for candidate in candidates if candidate.ticker not in excluded][:6 - len(existing)]


def summarize(
    settings: AppSettings, day: str, evidence: list[Evidence], *,
    cutoff: datetime, coverage: dict[str, ChannelCoverage], required_lead: str | None = None,
    focus_candidates: list[StockFocus] | None = None, chart: ReportChart | None = None,
    source_status: list[str] | None = None, previous_cutoff: datetime | None = None,
    findings: list[str] | None = None,
) -> tuple[str, list[ReportItem], ReportSentiment, list[StockFocus]]:
    known = {item.id: item for item in evidence}
    issues = findings if findings is not None else []
    prompt = render_prompt(
        "summarize_edition.md",
        day=day,
        cutoff=cutoff.isoformat(timespec="minutes"),
        required_lead=required_lead or "keiner",
        previous_cutoff=previous_cutoff.isoformat(timespec="minutes") if previous_cutoff else "unbekannt",
        filing_guidance=load_prompt("filing_guidance.md") if any(e.kind == "filing" for e in evidence)
        else "Für diese Ausgabe liegen keine Filings vor. Lasse die Rubrik aus.",
        channels=json.dumps(
            [
                {"channel_id": channel_id, "name": channel.name, "latest_video_id": channel.latest_video_id}
                for channel_id, channel in coverage.items()
            ],
            ensure_ascii=False,
        ),
        evidence=_source_json(evidence),
        focus_candidates=json.dumps(
            [stock.model_dump(exclude_none=True) for stock in focus_candidates or []], ensure_ascii=False,
        ) if focus_candidates is not None else "keine begrenzte Vorauswahl",
        chart=json.dumps(chart.model_dump(exclude_none=True, exclude={"points"}) if chart else None, ensure_ascii=False),
        source_status=json.dumps(source_status or [], ensure_ascii=False),
    )
    # A rejected lead may be rewritten once within the existing worker time budget.
    timeout = settings.agent.research_timeout_seconds
    deadline = monotonic() + timeout
    usable = None
    for attempt in range(2):
        try:
            response = _complete(prompt, summarizer_model(settings), timeout)
            result = SummaryOutput.model_validate_json(response)
        except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired):
            if usable is None:
                raise
            result = usable
            break
        ids = result.lead.evidence_ids
        problem = source_problem(f"{result.headline} {result.lead.text}", ids, known)
        if required_lead and required_lead not in ids:
            problem = "Für den Einstieg fehlen vorgegebene Primärbelege"
        if problem:
            issues.append(f"Einstieg verworfen. {problem}.")
        elif lead_repeats_table(result.lead.text, ids, known):
            # A style issue alone must not replace a sourced edition with raw excerpts.
            usable = result
            problem = "Wiederhole nicht die Indextabelle. Wähle einen Vergleich und erkläre seine Aussagegrenze"
        else:
            break
        timeout = int(deadline - monotonic())
        if attempt or timeout < 30:
            if usable is None:
                raise ValueError(problem)
            result = usable
            break
        prompt += f"\n\nRedaktionelle Korrektur zum Einstieg. {problem}. Wähle eine belegte Fassung."

    items = [ReportItem(
        kind="assessment", text=result.lead.text, evidence_ids=list(dict.fromkeys(result.lead.evidence_ids)),
    )]
    for index, section in enumerate(result.sections, 1):
        problem = source_problem(f"{section.heading} {section.text}", section.evidence_ids, known)
        if problem:
            issues.append(f"Abschnitt {index} ausgelassen. {problem}.")
            continue
        items.append(ReportItem(
            kind="assessment", text=section.text, heading=section.heading,
            evidence_ids=list(dict.fromkeys(section.evidence_ids)),
        ))

    sentiment = unassessed_sentiment(coverage, evidence)
    market = result.market_sentiment
    if market and not source_problem(market.text, market.evidence_ids, known):
        sentiment.market = SentimentNote(text=market.text, evidence_ids=list(dict.fromkeys(market.evidence_ids)))

    latest_ids = {}
    for excerpt in evidence:
        if excerpt.video_id:
            latest_ids.setdefault(excerpt.video_id, set()).add(excerpt.id)
    evaluations = {entry.channel_id: entry for entry in result.channel_sentiment}
    for channel in sentiment.channels:
        evaluation = evaluations.get(channel.channel_id)
        possible = latest_ids.get(coverage[channel.channel_id].latest_video_id, set())
        if (evaluation and set(evaluation.evidence_ids) <= possible
                and not source_problem(evaluation.text, evaluation.evidence_ids, known)):
            channel.text = evaluation.text
            channel.evidence_ids = list(dict.fromkeys(evaluation.evidence_ids))

    stock_focus = _validated_stocks(result.focus_stocks, known)
    if focus_candidates is not None:
        allowed = {stock.ticker for stock in focus_candidates}
        stock_focus = [stock for stock in stock_focus if stock.ticker in allowed]
    return result.headline, items, sentiment, stock_focus


def _validated_stocks(stocks: list[SummaryStock], known: dict[str, Evidence]) -> list[StockFocus]:
    stock_focus = {}
    for stock in stocks:
        ids = list(dict.fromkeys(stock.evidence_ids))
        if source_problem(stock.reason, ids, known):
            continue
        ticker = re.compile(rf"(?<!\w){re.escape(stock.ticker)}(?!\w)")
        name = re.compile(rf"(?<!\w){re.escape(stock.name)}(?!\w)", re.IGNORECASE)
        source_texts = (
            f"{known[ref].title}\n{known[ref].excerpt}" for ref in ids
            if known[ref].kind in ("analysis", "primary", "video")
            or (known[ref].kind == "filing" and known[ref].excerpt.startswith(("[13F-EINZEL]", "[KONGRESS]")))
        )
        if any(ticker.search(source) or name.search(source) for source in source_texts):
            stock_focus.setdefault(
                stock.ticker, StockFocus(**stock.model_dump(exclude={"evidence_ids"}), evidence_ids=ids),
            )
    return list(stock_focus.values())


def fallback_items(evidence: list[Evidence]) -> list[ReportItem]:
    selected = {}
    for item in evidence:
        if not source_problem(item.excerpt, [item.id], {item.id: item}):
            selected.setdefault(item.video_id or item.id, item)
    return [
        ReportItem(kind="assessment", text=item.excerpt, evidence_ids=[item.id])
        for item in list(selected.values())[:5]
    ]


def market_items(evidence: list[Evidence]) -> list[ReportItem]:
    return [
        ReportItem(kind=item.kind, text=item.title, evidence_ids=[item.id])
        for item in evidence if item.kind in ("quote", "fundamental")
    ]
