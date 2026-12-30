from __future__ import annotations

import shutil
import time
from functools import lru_cache

from agents.daily_report import codex_signed_in, summarizer_model
from agents.market_sources import capital_iq_configured
from agents.models import AppSettings
from agents.paths import DATA_DIR
from agents.storage import read_json, write_json

STATUS_PATH = DATA_DIR / "runtime-sources.json"


@lru_cache(maxsize=1)
def _codex_signed_in(executable: str, _interval: int) -> bool:
    return codex_signed_in(executable)


def source_configuration(settings: AppSettings) -> dict:
    codex = shutil.which("codex")
    return {
        "model": summarizer_model(settings),
        "summarizer_configured": codex is not None and _codex_signed_in(codex, int(time.monotonic() // 30)),
        "summarizer_cli_available": codex is not None,
        "youtube_configured": bool(settings.youtube.channels),
        "trade_republic_configured": True,
        "capital_iq_configured": capital_iq_configured(),
    }


def report_worker_configuration(settings: AppSettings) -> None:
    current = source_configuration(settings)
    if current != read_json(STATUS_PATH):
        write_json(STATUS_PATH, current)
