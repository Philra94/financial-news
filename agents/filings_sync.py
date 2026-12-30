from __future__ import annotations

import fcntl
import logging
import os
import time
from datetime import date, timedelta
from pathlib import Path
from xml.etree.ElementTree import ParseError
from zipfile import BadZipFile

import httpx

from agents.congress_filings import sync_house
from agents.filings import FEATURED_MANAGERS, MANAGER_LIMIT, filings_store
from agents.paths import DATA_DIR
from agents.sec_filings import Edgar, import_archives
from agents.storage import read_json, write_json

logger = logging.getLogger(__name__)
_RANKING = DATA_DIR / "filings-archives" / "ranking.json"


def _failure(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"Amtliche Quelle antwortet mit HTTP {exc.response.status_code}."
    if isinstance(exc, httpx.TimeoutException):
        return "Zeitlimit beim Zugriff auf die amtliche Quelle erreicht."
    return "Abruf oder Verarbeitung fehlgeschlagen. Details stehen im Worker-Protokoll."


def sync(source: str = "all", since: date | None = None, *, watch: bool = False) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with (DATA_DIR / "filings.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            logger.info("Ein Filings-Abruf läuft bereits.")
            return
        while True:
            try:
                _sync(source, since or date.today() - timedelta(days=90))
            except Exception:
                if not watch:
                    raise
                logger.exception("Filings-Worker wird den Abruf wiederholen.")
            if not watch:
                return
            time.sleep(3600)


def _sync(source: str, since: date) -> None:
    store = filings_store()
    if source in ("all", "sec"):
        agent = os.getenv("FINNEWS_SEC_USER_AGENT", "").strip()
        if not agent:
            store.set_status("sec", "waiting", "Für den automatischen SEC-Abruf fehlt die Kontaktangabe FINNEWS_SEC_USER_AGENT.")
        else:
            try:
                with httpx.Client(timeout=45, follow_redirects=True, headers={"User-Agent": agent}) as client:
                    edgar = Edgar(client)
                    archives = edgar.archives(2)
                    names = [path.name for path in archives]
                    managers = store.overview().managers
                    ranked = sum(manager.rank is not None for manager in managers)
                    featured = {manager.cik for manager in managers if manager.investor}
                    if ranked != MANAGER_LIMIT or featured != FEATURED_MANAGERS.keys() or read_json(_RANKING, []) != names:
                        store.set_status("sec", "partial", "Die SEC-Rangliste und die Portfolios werden aktualisiert.")
                        managers = import_archives(store, archives)
                        write_json(_RANKING, names)
                    number, failed = edgar.sync(store, managers)
                detail = f"{len(managers)} Manager, {number} neue Einreichungen."
                if failed:
                    detail += f" Abruflücken bei {failed} Managern."
                store.set_status("sec", "partial" if failed else "ready", detail)
            except (httpx.HTTPError, ValueError, KeyError, BadZipFile, StopIteration) as exc:
                logger.warning("SEC-Sync: %s", exc)
                store.set_status("sec", "unavailable", _failure(exc))

    if source in ("all", "house"):
        try:
            with httpx.Client(timeout=30, follow_redirects=True) as client:
                number, failed = sync_house(store, client, since)
            reviews = store.review_count("house")
            detail = f"{number} neue Berichte. {reviews} Dokumente zur Sichtprüfung."
            if failed:
                detail += f" {failed} Dokumente konnten nicht geladen werden."
            store.set_status("house", "partial" if reviews or failed else "ready", detail)
        except (httpx.HTTPError, ValueError, KeyError, BadZipFile, ParseError) as exc:
            logger.warning("House-Sync: %s", exc)
            store.set_status("house", "unavailable", _failure(exc))


def seed_archives(paths: list[Path]) -> int:
    store = filings_store()
    managers = import_archives(store, paths)
    store.set_status("sec", "partial", f"{len(managers)} Manager aus amtlichen SEC-Archiven. Live-Abruf läuft separat.")
    return len(managers)
