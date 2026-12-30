from __future__ import annotations

import logging
import re
import shutil
import subprocess
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from io import BytesIO
from urllib.parse import urlsplit
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import httpx
from pypdf import PdfReader
from pypdf.errors import PdfReadError

from agents.filings import Action, FilingsStore, Trade

HOUSE = "https://disclosures-clerk.house.gov/public_disc"
SENATE = "https://efdsearch.senate.gov/search/home/"
logger = logging.getLogger(__name__)

_DATE = r"\d{1,2}/\d{1,2}/\d{4}"
_DOLLARS = r"\$\s*[\d,]+"
_ROW = re.compile(
    rf"^(?P<asset>.+?)\s+(?P<action>P|S|E)(?:\s*\((?:partial|full)\))?"
    rf"\s+(?P<trade>{_DATE})\s+(?:{_DATE}|N[/.]?A|--|\s*)"
    rf"\s+(?P<amount>(?:[Oo]ver\s+)?{_DOLLARS}(?:\s*(?:-|–|to)\s*{_DOLLARS})?)",
    re.IGNORECASE,
)
_ASSET_TYPE = re.compile(r"\s*\[([A-Z]{1,4})[\]}]", re.IGNORECASE)
_TICKER = re.compile(r"\(([A-Z][A-Z0-9.\-]{0,9})\)\s*$")
_KIND = {"P": "purchase", "S": "sale", "E": "exchange"}
_OWNER = {"SP": "Ehepartner", "DC": "Unterhaltsberechtigtes Kind", "JT": "Gemeinsam", "SELF": "Selbst"}


@dataclass(frozen=True)
class HouseReport:
    id: str
    person: str
    district: str
    filed: date
    url: str


def _us_date(value: str) -> date:
    return datetime.strptime(value.strip(), "%m/%d/%Y").date()


def house_index(raw: bytes, year: int) -> list[HouseReport]:
    with ZipFile(BytesIO(raw)) as archive:
        contents = ET.fromstring(archive.read(f"{year}FD.xml"))
    reports = []
    for entry in contents.findall("Member"):
        identifier = entry.findtext("DocID", "").strip()
        if entry.findtext("FilingType", "").strip() != "P" or not identifier.isascii() or not identifier.isdigit():
            continue
        name = " ".join(value for part in ("First", "Last", "Suffix") if (value := entry.findtext(part, "").strip()))
        reports.append(HouseReport(
            id=f"house:{identifier}", person=name, district=entry.findtext("StateDst", "").strip(),
            filed=_us_date(entry.findtext("FilingDate", "")), url=f"{HOUSE}/ptr-pdfs/{year}/{identifier}.pdf",
        ))
    return reports


def _ocr(raw: bytes, page: int) -> str:
    if not shutil.which("tesseract") or not shutil.which("pdftoppm"):
        return ""
    raster = subprocess.run(
        ["pdftoppm", "-f", str(page), "-l", str(page), "-singlefile", "-r", "240", "-gray", "-png", "-"],
        input=raw, capture_output=True, timeout=30, check=True,
    ).stdout
    return subprocess.run(
        ["tesseract", "stdin", "stdout", "--psm", "6"],
        input=raster, capture_output=True, timeout=30, check=True,
    ).stdout.decode()


def parse_house_pages(report: HouseReport, pages: list[tuple[str, bool]]) -> tuple[list[Trade], bool]:
    trades: list[Trade] = []
    needs_review = False
    for page, (paragraph, from_ocr) in enumerate(pages, 1):
        lines = [line.strip() for line in paragraph.splitlines() if line.strip()]
        if not lines:
            needs_review = True
            continue
        for index, line in enumerate(lines):
            match = _ROW.match(line)
            if not match:
                continue
            asset = match["asset"].strip(" _")
            amount = match["amount"]
            following = lines[index + 1] if index + 1 < len(lines) else ""
            if _ROW.match(following) or re.match(r"(?i)^(FILING|DESCRIPTION|SUBHOLDING|CERTIFICATION|\*)", following):
                following = ""
            amount_tail = re.search(_DOLLARS, following)
            if amount.count("$") == 1 and amount_tail:
                amount = f"{amount} - {amount_tail.group()}"
                following = following[:amount_tail.start()].strip(" -")
            if amount.count("$") < 2 and not amount.casefold().startswith("over"):
                needs_review = True
                continue
            owner = "Nicht ausgewiesen" if from_ocr else "Selbst"
            asset = re.sub(r"^\d+\s+(?=SP\b|DC\b|JT\b)", "", asset)
            first_word, _, remainder = asset.partition(" ")
            if first_word.upper() in _OWNER:
                owner, asset = _OWNER[first_word.upper()], remainder.strip()
            if following and not _ASSET_TYPE.search(asset):
                asset = f"{asset} {following}"
            asset_type = _ASSET_TYPE.search(asset)
            asset = _ASSET_TYPE.sub("", asset).strip()
            ticker = _TICKER.search(asset)
            if ticker:
                asset = asset[:ticker.start()].strip()
            try:
                traded = _us_date(match["trade"])
            except ValueError:
                needs_review = True
                continue
            if traded > report.filed or not asset:
                needs_review = True
                continue
            trades.append(Trade(
                line=len(trades) + 1, chamber="house", person=report.person, district=report.district,
                owner=owner, asset=" ".join(asset.split()), ticker=ticker[1] if ticker else None,
                asset_type=asset_type[1].upper() if asset_type else "", action=_KIND[match["action"].upper()],
                traded=traded, filed=report.filed, amount=" ".join(amount.split()), page=page,
                url=f"{report.url}#page={page}",
            ))
    return trades, needs_review or not trades


def parse_house_pdf(report: HouseReport, raw: bytes) -> tuple[list[Trade], bool]:
    reader = PdfReader(BytesIO(raw))
    if len(reader.pages) > 100:
        raise ValueError("PDF überschreitet das Seitenlimit.")
    pages = []
    for page, pdf_page in enumerate(reader.pages, 1):
        text = pdf_page.extract_text(extraction_mode="layout")
        use_ocr = len(text.strip()) < 50
        if use_ocr:
            try:
                text = _ocr(raw, page)
            except (subprocess.SubprocessError, UnicodeError) as exc:
                logger.warning("OCR fehlgeschlagen für %s Seite %s: %s", report.id, page, exc)
        pages.append((text, use_ocr))
    return parse_house_pages(report, pages)


def sync_house(store: FilingsStore, client: httpx.Client, since: date) -> tuple[int, int]:
    reports: list[HouseReport] = []
    for year in range(since.year, date.today().year + 1):
        response = client.get(f"{HOUSE}/financial-pdfs/{year}FD.zip")
        if response.status_code == 404 and year == date.today().year and reports:
            continue
        response.raise_for_status()
        reports.extend(report for report in house_index(response.content, year) if report.filed >= since)
    known = store.ptr_ids("house")
    imported, failed = 0, 0
    for report in sorted(reports, key=lambda entry: (entry.filed, entry.id), reverse=True):
        if report.id in known:
            continue
        try:
            response = client.get(report.url)
            response.raise_for_status()
            trades, review = parse_house_pdf(report, response.content)
            store.save_ptr("house", report.id, report.filed, report.url, trades, review=review)
            imported += 1
        except (httpx.HTTPError, PdfReadError, ValueError) as exc:
            logger.warning("House PTR %s: %s", report.id, exc)
            failed += 1
            if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (403, 429):
                raise
        time.sleep(0.45)
    return imported, failed


class _Tables(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag == "tr":
            self.row = []
        elif tag in ("td", "th") and self.row is not None:
            self.cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self.row is not None and self.cell is not None:
            self.row.append(" ".join(" ".join(self.cell).split()))
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row = None

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)


def import_senate(store: FilingsStore, html: str, url: str, person: str, filed: date) -> int:
    parsed = urlsplit(url)
    document = re.fullmatch(r"/search/view/(?:ptr|paper)/([a-fA-F0-9-]{8,64})/?", parsed.path)
    if parsed.scheme != "https" or parsed.netloc != "efdsearch.senate.gov" or document is None:
        raise ValueError("Für den Import ist der amtliche eFD-Dokumentlink erforderlich.")
    parser = _Tables()
    parser.feed(html)
    labels: list[str] = []
    trades = []
    for row in parser.rows:
        normalized = [value.casefold() for value in row]
        if "transaction date" in normalized and "asset name" in normalized and "amount" in normalized:
            labels = normalized
            continue
        if not labels or len(row) != len(labels):
            continue
        fields = dict(zip(labels, row))
        asset, amount = fields["asset name"], fields["amount"]
        if not asset or not amount:
            continue
        kind = fields.get("type", "").casefold()
        action: Action = (
            "purchase" if kind.startswith("purchase") else
            "sale" if kind.startswith("sale") else
            "exchange" if kind.startswith("exchange") else "other"
        )
        ticker = fields.get("ticker", "")
        ticker = ticker if re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", ticker) else None
        trades.append(Trade(
            line=len(trades) + 1, chamber="senate", person=person,
            owner=fields.get("owner", "") or "Nicht ausgewiesen",
            asset=asset, ticker=ticker, asset_type=fields.get("asset type", ""), action=action,
            traded=_us_date(fields["transaction date"]), filed=filed, amount=amount, url=url,
        ))
    if not trades:
        raise ValueError("Keine auswertbare eFD-Transaktionstabelle im gespeicherten HTML.")
    store.save_ptr("senate", f"senate:{document[1]}", filed, url, trades)
    store.set_status("senate", "partial", "Manueller Import amtlicher eFD-Meldungen. Umfang hängt von den importierten Berichten ab.")
    return len(trades)
