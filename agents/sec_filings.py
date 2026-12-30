from __future__ import annotations

import csv
import logging
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from io import TextIOWrapper
from itertools import groupby
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urljoin
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import httpx

from agents.filings import (
    FEATURED_MANAGERS, MANAGER_LIMIT, FilingsStore, Manager, Position, SecFiling, effective_filings,
)
from agents.paths import DATA_DIR

DATASETS = "https://www.sec.gov/data-research/sec-markets-data/form-13f-data-sets"
EDGAR = "https://www.sec.gov/Archives/edgar/data"
SEC_SUBMISSIONS = "https://data.sec.gov/submissions"
FORMS = {"13F-HR", "13F-HR/A", "13F-NT", "13F-NT/A"}
logger = logging.getLogger(__name__)


def filing_url(cik: str, accession: str) -> str:
    return f"{EDGAR}/{int(cik)}/{accession.replace('-', '')}/{accession}-index.htm"


def _amendment(form: str, amendment_type: str) -> str:
    if form.startswith("13F-NT"):
        return "notice"
    if form == "13F-HR":
        return "original"
    return "restatement" if amendment_type.upper() == "RESTATEMENT" else "addition"


def _date(value: str) -> date:
    if re.fullmatch(r"\d{4}-\d\d-\d\d", value):
        return date.fromisoformat(value)
    if re.fullmatch(r"\d\d-\d\d-\d{4}", value):
        return datetime.strptime(value, "%m-%d-%Y").date()
    return datetime.strptime(value, "%d-%b-%Y").date()


def _rows(archive: ZipFile, table: str):
    filename = next(name for name in archive.namelist() if Path(name).name.upper() == f"{table}.TSV")
    with archive.open(filename) as binary, TextIOWrapper(binary, encoding="utf-8-sig") as stream:
        yield from csv.DictReader(stream, delimiter="\t")


def _metadata(archive: ZipFile) -> list[SecFiling]:
    covers = {row["ACCESSION_NUMBER"]: row for row in _rows(archive, "COVERPAGE")}
    summaries = {row["ACCESSION_NUMBER"]: row for row in _rows(archive, "SUMMARYPAGE")}
    items = []
    for row in _rows(archive, "SUBMISSION"):
        accession, form = row["ACCESSION_NUMBER"], row["SUBMISSIONTYPE"]
        if form not in FORMS or not row["PERIODOFREPORT"]:
            continue
        cover = covers.get(accession, {})
        summary = summaries.get(accession, {})
        cik = row["CIK"].zfill(10)
        filed = _date(row["FILING_DATE"])
        period = _date(row["PERIODOFREPORT"])
        if period > filed or (period.month, period.day) not in ((3, 31), (6, 30), (9, 30), (12, 31)):
            continue
        items.append(SecFiling(
            id=accession, cik=cik, manager=(cover.get("FILINGMANAGER_NAME") or cik).strip(),
            period=period, filed=filed, url=filing_url(cik, accession),
            value=int(summary.get("TABLEVALUETOTAL") or 0) * (1000 if filed < date(2023, 1, 3) else 1),
            amendment=_amendment(form, cover.get("AMENDMENTTYPE") or ""),
            amendment_number=int(cover.get("AMENDMENTNO") or 0),
            combination="COMBINATION" in (cover.get("REPORTTYPE") or "").upper(),
            confidential=(summary.get("ISCONFIDENTIALOMITTED") or "").strip().casefold() in {"y", "true", "1"},
            positions=[],
        ))
    return items


def import_archives(store: FilingsStore, paths: list[Path]) -> list[Manager]:
    by_archive = {}
    all_metadata = {}
    for path in paths:
        with ZipFile(path) as archive:
            items = _metadata(archive)
        by_archive[path] = items
        all_metadata.update((entry.id, entry) for entry in items)

    grouped: dict[tuple[str, date], list[SecFiling]] = defaultdict(list)
    for entry in all_metadata.values():
        grouped[(entry.cik, entry.period)].append(entry)
    portfolios = [(key, chain) for key, entries in grouped.items() if (chain := effective_filings(entries))]
    if not portfolios:
        raise ValueError("Keine gültigen 13F-Bestandsmeldungen im Datensatz.")
    eligible = [day for day, count in _period_counts(portfolios).items() if count >= MANAGER_LIMIT]
    if not eligible:
        raise ValueError(f"Kein Quartal im Archiv umfasst mindestens {MANAGER_LIMIT} Manager mit Bestandsmeldungen.")
    period = max(eligible)
    ordered = sorted(
        ((cik, chain) for (cik, day), chain in portfolios if day == period and any(filing.value for filing in chain)),
        key=lambda entry: (-sum(filing.value for filing in entry[1]), entry[0]),
    )[:MANAGER_LIMIT]
    managers = [Manager(
        cik=cik, rank=index, name=FEATURED_MANAGERS[cik][1] if cik in FEATURED_MANAGERS else chain[0].manager,
        period=period,
        value=sum(filing.value for filing in chain),
    ) for index, (cik, chain) in enumerate(ordered, 1)]
    tracked = {manager.cik for manager in managers}
    for cik, (_, name) in FEATURED_MANAGERS.items():
        if cik in tracked:
            continue
        chain = effective_filings(grouped.get((cik, period), []))
        managers.append(Manager(cik=cik, rank=None, name=name, period=period, value=sum(entry.value for entry in chain)))
    tracked.update(FEATURED_MANAGERS)
    store.seed(managers, _archive_filings(by_archive, tracked, store.sec_ids()))
    return managers


def _archive_filings(by_archive: dict[Path, list[SecFiling]], tracked: set[str], known: set[str]):
    for path, entries in by_archive.items():
        selected = {entry.id: entry for entry in entries if entry.cik in tracked and entry.id not in known}
        imported: set[str] = set()
        with ZipFile(path) as archive:
            for accession, rows in groupby(_rows(archive, "INFOTABLE"), key=lambda row: row["ACCESSION_NUMBER"]):
                filing = selected.get(accession)
                if filing is None:
                    continue
                if accession in imported:
                    raise ValueError(f"SEC-Bestandszeilen für {accession} sind im Archiv nicht zusammenhängend.")
                positions = [Position(
                    cusip=row["CUSIP"].upper(), issuer=row["NAMEOFISSUER"],
                    security_class=row["TITLEOFCLASS"], unit=row["SSHPRNAMTTYPE"],
                    option=(row.get("PUTCALL") or "").upper(), quantity=int(row["SSHPRNAMT"]),
                    value=int(row["VALUE"]) * (1000 if filing.filed < date(2023, 1, 3) else 1),
                ) for row in rows if row["CUSIP"]]
                if positions:
                    imported.add(accession)
                    yield filing.model_copy(update={"positions": positions})
        known.update(imported)
        for filing in selected.values():
            if filing.amendment == "notice":
                known.add(filing.id)
                yield filing


def _period_counts(portfolios):
    counts = defaultdict(int)
    for (_, period), chain in portfolios:
        if sum(entry.value for entry in chain) > 0:
            counts[period] += 1
    return counts


class Edgar:
    def __init__(self, client: httpx.Client):
        self.client = client
        self.last_request = 0.0

    def request(self, url: str) -> httpx.Response:
        self._pace()
        response = self.client.get(url)
        response.raise_for_status()
        return response

    def _pace(self) -> None:
        time.sleep(max(0, self.last_request + 0.35 - time.monotonic()))
        self.last_request = time.monotonic()

    def archives(self, count: int) -> list[Path]:
        page = self.request(DATASETS).text
        relative = dict.fromkeys(re.findall(
            r'href="(/files/[^"]+/form-13f-data-sets/[^"/]+_form13f\.zip)"', page, re.I,
        ))
        if not relative:
            raise ValueError("Auf der SEC-Seite wurden keine 13F-Archive gefunden.")
        cache = DATA_DIR / "filings-archives"
        cache.mkdir(parents=True, exist_ok=True)
        paths = []
        for link in list(relative)[:count]:
            path = cache / Path(link).name
            if not path.is_file():
                self._pace()
                with self.client.stream("GET", urljoin(DATASETS, link)) as response:
                    response.raise_for_status()
                    with NamedTemporaryFile(dir=cache, delete=False) as output:
                        temp = Path(output.name)
                        try:
                            for chunk in response.iter_bytes():
                                output.write(chunk)
                            output.flush()
                            with ZipFile(temp) as archive:
                                if not archive.namelist():
                                    raise ValueError("SEC-Archiv ist leer.")
                            temp.replace(path)
                        finally:
                            temp.unlink(missing_ok=True)
            paths.append(path)
        return paths

    def sync(self, store: FilingsStore, managers: list[Manager]) -> tuple[int, int]:
        known = store.sec_ids()
        missing, imported = 0, 0
        recent_amendments = date.today() - timedelta(days=30)
        for manager in sorted(managers, key=lambda entry: entry.investor is None):
            try:
                recent = self.request(f"{SEC_SUBMISSIONS}/CIK{manager.cik}.json").json()["filings"]["recent"]
                recent_holdings_periods: set[str] = set()
                if manager.investor:
                    holdings_periods = {
                        reported for form, reported in zip(recent["form"], recent["reportDate"], strict=True)
                        if form in ("13F-HR", "13F-HR/A") and reported
                    }
                    recent_holdings_periods = set(sorted(holdings_periods)[-2:])
                for index, form in enumerate(recent["form"]):
                    accession = recent["accessionNumber"][index]
                    if form not in FORMS or accession in known:
                        continue
                    filed = date.fromisoformat(recent["filingDate"][index])
                    reported = recent["reportDate"][index]
                    if not reported:
                        continue
                    period = date.fromisoformat(reported)
                    relevant_amendment = form.endswith("/A") and filed >= recent_amendments
                    if period < manager.period and reported not in recent_holdings_periods and not relevant_amendment:
                        continue
                    if period > filed or (period.month, period.day) not in ((3, 31), (6, 30), (9, 30), (12, 31)):
                        continue
                    filing = self.load_filing(manager, accession, form, filed, period, recent["primaryDocument"][index])
                    store.add_sec([filing])
                    known.add(accession)
                    imported += 1
            except (httpx.HTTPError, ValueError, KeyError, ET.ParseError, StopIteration) as exc:
                missing += 1
                logger.warning("EDGAR CIK %s: %s", manager.cik, exc)
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (403, 429):
                    raise
        return imported, missing

    def load_filing(self, manager: Manager, accession: str, form: str, filed: date, period: date, primary: str) -> SecFiling:
        base = f"{EDGAR}/{int(manager.cik)}/{accession.replace('-', '')}"
        cover = _xml(self.request(f"{base}/{Path(primary).name}").content)
        amendment = _amendment(form, cover.findtext(".//amendmentType", ""))
        positions = []
        if amendment != "notice":
            files = self.request(f"{base}/index.json").json()["directory"]["item"]
            for entry in files:
                name = entry["name"]
                if not re.fullmatch(r"[A-Za-z0-9_.-]+\.xml", name, re.I) or name == Path(primary).name:
                    continue
                table = _xml(self.request(f"{base}/{name}").content)
                if table.tag == "informationTable":
                    positions = [_position(element) for element in table.findall("infoTable")]
                    break
            if not positions and int(cover.findtext(".//tableEntryTotal", "0")):
                raise ValueError("Die amtliche Bestandstabelle fehlt.")
        return SecFiling(
            id=accession, cik=manager.cik, manager=manager.name, period=period, filed=filed,
            url=filing_url(manager.cik, accession), amendment=amendment,
            amendment_number=int(cover.findtext(".//amendmentNo") or 0),
            combination="COMBINATION" in cover.findtext(".//reportType", "").upper(),
            confidential=cover.findtext(".//isConfidentialOmitted", "").strip().casefold() in {"y", "true", "1"},
            value=int(cover.findtext(".//tableValueTotal") or 0), positions=positions,
        )


def _xml(raw: bytes) -> ET.Element:
    root = ET.fromstring(raw)
    for element in root.iter():
        element.tag = element.tag.rsplit("}", 1)[-1]
    return root


def _position(element: ET.Element) -> Position:
    return Position(
        cusip=element.findtext("cusip", "").upper(), issuer=element.findtext("nameOfIssuer", ""),
        security_class=element.findtext("titleOfClass", ""), unit=element.findtext(".//sshPrnamtType", ""),
        option=element.findtext("putCall", "").upper(), quantity=int(element.findtext(".//sshPrnamt", "0")),
        value=int(element.findtext("value", "0")),
    )
