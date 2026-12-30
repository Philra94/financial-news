from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, computed_field

from agents.paths import DATA_DIR

Source = Literal["sec", "house", "senate"]
Chamber = Literal["house", "senate"]
Action = Literal["purchase", "sale", "exchange", "other"]
MANAGER_LIMIT = 200
FEATURED_MANAGERS = {
    "0002026053": ("Bill Ackman", "Pershing Square Inc."),
    "0001067983": ("Warren Buffett", "Berkshire Hathaway Inc."),
    "0001549575": ("Mohnish Pabrai", "Dalal Street, LLC"),
    "0001536411": ("Stanley Druckenmiller", "Duquesne Family Office LLC"),
    "0001709323": ("Li Lu", "Himalaya Capital Management LLC"),
    # New Money: https://www.youtube.com/watch?v=M3Y7xsWyHxo and https://www.youtube.com/watch?v=z13F_wgeTsA
    "0001061768": ("Seth Klarman", "Baupost Group LLC"),
    "0001649339": ("Michael Burry", "Scion Asset Management, LLC"),
    # Joseph Carlson: https://www.youtube.com/watch?v=_fWGdsk6BN8 and https://www.youtube.com/watch?v=t_YoPlGZ_ws
    "0001647251": ("Chris Hohn", "TCI Fund Management Ltd"),
    "0001697868": ("Dev Kantesaria", "Valley Forge Capital Management, LP"),
    "0001569205": ("Terry Smith", "Fundsmith LLP"),
    "0001671657": ("Pat Dorsey", "Dorsey Asset Management, LLC"),
    "0001631014": ("Mark Massey", "AltaRock Partners LP"),
    "0001541617": ("Brad Gerstner", "Altimeter Capital Management, LP"),
    "0001112520": ("Chuck Akre", "Akre Capital Management LLC"),
    "0001115373": ("Christopher Bloomstran", "Semper Augustus Investments Group LLC"),
    # Joseph Carlson: https://www.youtube.com/watch?v=oiNDKCn1Dj4 and https://www.youtube.com/watch?v=Cy-QyPRyxfc
    "0001454502": ("Triple Frond Partners", "Triple Frond Partners LLC"),
    "0001766504": ("Josh Tarasoff", "Greenlea Lane Capital Management, LLC"),
    "0001034524": ("Polen Capital", "Polen Capital Management LLC"),
    "0001376879": ("AKO Capital", "AKO Capital LLP"),
    "0001345471": ("Nelson Peltz", "Trian Fund Management, L.P."),
    # Joseph Carlson: https://www.youtube.com/watch?v=-UP4H0W4kVM
    "0000921669": ("Carl Icahn", "Icahn Carl C"),
    "0001167483": ("Chase Coleman", "Tiger Global Management LLC"),
    "0001489933": ("David Einhorn", "DME Capital Management, LP (Greenlight Capital)"),
    "0001166559": ("Bill Gates", "Gates Foundation Trust"),
    "0001040273": ("Daniel Loeb", "Third Point LLC"),
    # Joseph Carlson: https://www.youtube.com/watch?v=N5RdNlJ642Y
    "0000949509": ("Howard Marks", "Oaktree Capital Management LP"),
    "0000860643": ("Thomas Russo", "Gardner Russo & Quinn LLC"),
}

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    name TEXT PRIMARY KEY, checked TEXT NOT NULL, successful TEXT,
    status TEXT NOT NULL, detail TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS managers (
    cik TEXT PRIMARY KEY, rank INTEGER NOT NULL UNIQUE, name TEXT NOT NULL,
    period TEXT NOT NULL, value INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS sec_filings (
    id TEXT PRIMARY KEY, cik TEXT NOT NULL, period TEXT NOT NULL,
    filed TEXT NOT NULL, available TEXT, payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sec_portfolios ON sec_filings(cik, period, filed);
CREATE INDEX IF NOT EXISTS sec_available ON sec_filings(available);
CREATE TABLE IF NOT EXISTS ptr_reports (
    id TEXT PRIMARY KEY, chamber TEXT NOT NULL, filed TEXT NOT NULL,
    available TEXT, url TEXT NOT NULL, review INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ptr_trades (
    report TEXT NOT NULL REFERENCES ptr_reports(id), line INTEGER NOT NULL,
    chamber TEXT NOT NULL, filed TEXT NOT NULL, action TEXT NOT NULL,
    search_text TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(report, line)
);
CREATE INDEX IF NOT EXISTS ptr_listing ON ptr_trades(filed DESC, report DESC, line);
CREATE INDEX IF NOT EXISTS ptr_available ON ptr_reports(available);
"""


class Position(BaseModel):
    cusip: str
    issuer: str
    security_class: str
    unit: str
    option: str = ""
    quantity: int = Field(ge=0)
    value: int = Field(ge=0)

    def key(self) -> tuple[str, str, str, str]:
        return self.cusip, self.security_class.casefold(), self.unit, self.option


class SecFiling(BaseModel):
    id: str
    cik: str
    manager: str
    period: date
    filed: date
    url: str
    value: int
    amendment: Literal["original", "restatement", "addition", "notice"]
    amendment_number: int = 0
    combination: bool = False
    confidential: bool = False
    positions: list[Position]


class Manager(BaseModel):
    cik: str
    rank: int | None
    name: str
    period: date
    value: int

    @computed_field
    @property
    def investor(self) -> str | None:
        featured = FEATURED_MANAGERS.get(self.cik)
        return featured[0] if featured else None

    @classmethod
    def from_row(cls, row: sqlite3.Row) -> Manager:
        fields = dict(row)
        if fields["rank"] > MANAGER_LIMIT:
            fields["rank"] = None
        return cls(**fields)


class Holding(Position):
    change: int | None = None
    movement: Literal["new", "increased", "reduced", "absent", "unchanged", "unknown"]


class Portfolio(BaseModel):
    manager: Manager
    period: date
    periods: list[date]
    filed: date
    previous_period: date | None
    links: list[str]
    previous_links: list[str]
    positions: list[Holding]
    total: int = 0
    value: int
    combination: bool


class Trade(BaseModel):
    line: int
    chamber: Chamber
    person: str
    district: str = ""
    owner: str
    asset: str
    ticker: str | None = None
    asset_type: str = ""
    action: Action
    traded: date
    filed: date
    amount: str
    page: int | None = None
    url: str


class TradePage(BaseModel):
    trades: list[Trade]
    total: int


class PendingReport(BaseModel):
    filed: date
    url: str


class SourceStatus(BaseModel):
    name: Source
    status: Literal["waiting", "ready", "partial", "unavailable"]
    detail: str
    checked: datetime | None = None
    successful: datetime | None = None


class TrackerOverview(BaseModel):
    managers: list[Manager]
    sources: list[SourceStatus]


def clock() -> str:
    return datetime.now(UTC).isoformat()


def effective_filings(filings: Iterable[SecFiling]) -> list[SecFiling]:
    active: list[SecFiling] = []
    for filing in sorted(filings, key=lambda entry: (entry.filed, entry.amendment_number, entry.id)):
        if filing.amendment in ("original", "restatement"):
            active = [filing]
        elif filing.amendment == "notice":
            active = []
        elif active:
            active.append(filing)
    return active


def _aggregate(filings: Iterable[SecFiling]) -> dict[tuple[str, str, str, str], Position]:
    result: dict[tuple[str, str, str, str], Position] = {}
    for filing in filings:
        for position in filing.positions:
            if position.cusip == "000000000" or not position.quantity:
                continue
            key = position.key()
            prior = result.get(key)
            result[key] = position.model_copy(update={
                "quantity": position.quantity + (prior.quantity if prior else 0),
                "value": position.value + (prior.value if prior else 0),
            })
    return result


def complete_public_table(filings: list[SecFiling]) -> bool:
    return bool(filings) and all(
        not filing.confidential and not any(position.cusip == "000000000" for position in filing.positions)
        and bool(filing.positions)
        for filing in filings
    )


def compare_holdings(filings: list[SecFiling], previous: list[SecFiling]) -> list[Holding]:
    current = _aggregate(filings)
    prior = _aggregate(previous)
    # A change in share class or CUSIP for the same issuer needs separate reconciliation.
    current_classes = {(entry.issuer.casefold(), entry.unit, entry.option) for entry in current.values()}
    prior_classes = {(entry.issuer.casefold(), entry.unit, entry.option) for entry in prior.values()}
    partial_scope = any(entry.combination for entry in filings)
    comparable = (complete_public_table(filings) and complete_public_table(previous)
                  and partial_scope == any(entry.combination for entry in previous))
    can_compare_presence = comparable and not partial_scope
    holdings = []
    for key, entry in current.items():
        before = prior.get(key)
        delta = entry.quantity - before.quantity if before and comparable else None
        movement = "unknown"
        if delta is not None:
            movement = "increased" if delta > 0 else "reduced" if delta < 0 else "unchanged"
        elif can_compare_presence and (entry.issuer.casefold(), entry.unit, entry.option) not in prior_classes:
            movement, delta = "new", entry.quantity
        holdings.append(Holding(**entry.model_dump(), change=delta, movement=movement))
    if can_compare_presence:
        for key, entry in prior.items():
            if key not in current and (entry.issuer.casefold(), entry.unit, entry.option) not in current_classes:
                holdings.append(Holding(
                    **entry.model_copy(update={"quantity": 0, "value": 0}).model_dump(),
                    change=-entry.quantity, movement="absent",
                ))
    return sorted(holdings, key=lambda item: (-item.value, item.issuer.casefold(), item.key()))


class FilingsStore:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.executescript(_SCHEMA)

    def connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    @contextmanager
    def write(self):
        with closing(self.connect()) as conn, conn:
            conn.execute("BEGIN IMMEDIATE")
            yield conn

    def set_status(self, source: Source, state: str, detail: str) -> None:
        stamp = clock()
        with self.write() as conn:
            conn.execute(
                """INSERT INTO sources VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET checked=excluded.checked,
                successful=coalesce(excluded.successful,sources.successful),
                status=excluded.status, detail=excluded.detail""",
                (source, stamp, stamp if state in ("ready", "partial") else None, state, detail),
            )

    def overview(self) -> TrackerOverview:
        with closing(self.connect()) as conn:
            rows = {row["name"]: dict(row) for row in conn.execute("SELECT * FROM sources")}
            managers = [Manager.from_row(row) for row in conn.execute("SELECT * FROM managers ORDER BY rank")]
        defaults = {
            "sec": "Der amtliche SEC-Startbestand steht aus.",
            "house": "Der erste Abruf des House Clerk steht aus.",
            "senate": "Amtliche eFD-Berichte sind über den manuellen Import verfügbar. Die automatische Abdeckung steht aus.",
        }
        return TrackerOverview(
            managers=managers,
            sources=[
                SourceStatus.model_validate(rows[name]) if name in rows else
                SourceStatus(name=name, status="waiting", detail=detail)
                for name, detail in defaults.items()
            ],
        )

    def seed(self, managers: list[Manager], filings: Iterable[SecFiling]) -> None:
        with self.write() as conn:
            conn.execute("DELETE FROM managers")
            conn.executemany("INSERT INTO managers VALUES (?, ?, ?, ?, ?)", [
                (entry.cik, entry.rank or MANAGER_LIMIT + index, entry.name, entry.period.isoformat(), entry.value)
                for index, entry in enumerate(managers, 1)
            ])
            self._insert_sec(conn, filings, None)

    def _insert_sec(self, conn: sqlite3.Connection, filings: Iterable[SecFiling], available: str | None) -> None:
        conn.executemany(
            "INSERT OR IGNORE INTO sec_filings VALUES (?, ?, ?, ?, ?, ?)",
            ((entry.id, entry.cik, entry.period.isoformat(), entry.filed.isoformat(),
              available, entry.model_dump_json()) for entry in filings),
        )

    def add_sec(self, filings: Iterable[SecFiling]) -> None:
        with self.write() as conn:
            self._insert_sec(conn, filings, clock())

    def sec_ids(self) -> set[str]:
        with closing(self.connect()) as conn:
            return {row[0] for row in conn.execute("SELECT id FROM sec_filings")}

    def _portfolios(self, cik: str, cutoff: str | None) -> dict[date, list[SecFiling]]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                """SELECT payload FROM sec_filings WHERE cik=?
                AND (? IS NULL OR COALESCE(available, '0000') <= ?)
                AND (? IS NULL OR filed <= substr(?,1,10))
                ORDER BY period DESC""", (cik, cutoff, cutoff, cutoff, cutoff),
            ).fetchall()
        periods: dict[date, list[SecFiling]] = {}
        for row in rows:
            entry = SecFiling.model_validate_json(row["payload"])
            periods.setdefault(entry.period, []).append(entry)
        return {day: chain for day, entries in periods.items() if (chain := effective_filings(entries))}

    def portfolio(self, cik: str, period: date | None = None, *, cutoff: str | None = None) -> Portfolio | None:
        with closing(self.connect()) as conn:
            row = conn.execute("SELECT * FROM managers WHERE cik=?", (cik,)).fetchone()
        if row is None:
            return None
        periods = self._portfolios(cik, cutoff)
        period = period or next(iter(periods), None)
        if period not in periods:
            return None
        previous_day = period.replace(day=1, month=period.month - 2) - timedelta(days=1)
        current, previous = periods[period], periods.get(previous_day, [])
        positions = compare_holdings(current, previous)
        return Portfolio(
            manager=Manager.from_row(row), period=period, periods=list(periods),
            filed=max(filing.filed for filing in current),
            previous_period=previous_day if previous else None, value=sum(entry.value for entry in current),
            links=[entry.url for entry in current], previous_links=[entry.url for entry in previous],
            positions=positions, total=len(positions), combination=any(entry.combination for entry in current),
        )

    def ptr_ids(self, chamber: Chamber) -> set[str]:
        with closing(self.connect()) as conn:
            return {row[0] for row in conn.execute("SELECT id FROM ptr_reports WHERE chamber=?", (chamber,))}

    def review_count(self, chamber: Chamber) -> int:
        with closing(self.connect()) as conn:
            return conn.execute("SELECT count(*) FROM ptr_reports WHERE chamber=? AND review=1", (chamber,)).fetchone()[0]

    def pending_reports(self, chamber: Chamber | None, limit: int, offset: int) -> list[PendingReport]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                """SELECT filed, url FROM ptr_reports WHERE review=1 AND (? IS NULL OR chamber=?)
                ORDER BY filed DESC, id DESC LIMIT ? OFFSET ?""", (chamber, chamber, limit, offset),
            ).fetchall()
        return [PendingReport(**dict(row)) for row in rows]

    def save_ptr(self, chamber: Chamber, report: str, filed: date, url: str, trades: list[Trade], *, review: bool = False) -> None:
        with self.write() as conn:
            result = conn.execute(
                "INSERT OR IGNORE INTO ptr_reports VALUES (?, ?, ?, ?, ?, ?)",
                (report, chamber, filed.isoformat(), clock(), url, review),
            )
            if result.rowcount:
                conn.executemany("INSERT INTO ptr_trades VALUES (?, ?, ?, ?, ?, ?, ?)", [
                    (report, trade.line, chamber, filed.isoformat(), trade.action,
                     " ".join((trade.person, trade.asset, trade.ticker or "", trade.district)).casefold(),
                     trade.model_dump_json()) for trade in trades
                ])

    def trade_page(
        self, chamber: Chamber | None, action: Action | None, query: str, limit: int, offset: int,
        *, stocks_only: bool = False,
    ) -> TradePage:
        key = query.casefold().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        filters = """WHERE (? IS NULL OR chamber=?) AND (? IS NULL OR action=?)
        AND search_text LIKE ? ESCAPE '\\' AND
        (?=0 OR lower(json_extract(payload, '$.asset_type')) IN ('st', 'stock', 'common stock'))"""
        parameters = (chamber, chamber, action, action, f"%{key}%", stocks_only)
        with closing(self.connect()) as conn:
            count = conn.execute(f"SELECT count(*) FROM ptr_trades {filters}", parameters).fetchone()[0]
            rows = conn.execute(
                f"""SELECT payload FROM ptr_trades {filters}
                ORDER BY filed DESC, report DESC, line LIMIT ? OFFSET ?""", (*parameters, limit, offset),
            ).fetchall()
        return TradePage(total=count, trades=[Trade.model_validate_json(row["payload"]) for row in rows])

    def recent_trades(self, start: str, end: str) -> list[Trade]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                """SELECT t.payload FROM ptr_reports r JOIN ptr_trades t ON t.report=r.id
                WHERE r.available>? AND r.available<=? AND r.review=0 AND t.action IN ('purchase','sale')
                ORDER BY t.filed DESC, t.report DESC, t.line""", (start, end),
            ).fetchall()
        return [Trade.model_validate_json(row["payload"]) for row in rows]

    def recent_sec(self, start: str, end: str) -> list[SecFiling]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                """SELECT f.payload FROM sec_filings f JOIN managers m ON m.cik=f.cik
                WHERE f.available>? AND f.available<=? ORDER BY m.rank, f.filed DESC, f.id DESC""",
                (start, end),
            ).fetchall()
        return [SecFiling.model_validate_json(row["payload"]) for row in rows]

    def quarter_filings(self, period: date, previous: date, cutoff: str) -> dict[str, dict[date, list[SecFiling]]]:
        with closing(self.connect()) as conn:
            rows = conn.execute(
                """SELECT f.payload FROM sec_filings f JOIN managers m ON m.cik=f.cik
                WHERE f.period IN (?, ?) AND COALESCE(f.available, '0000') <= ?
                AND f.filed <= substr(?,1,10)""", (period.isoformat(), previous.isoformat(), cutoff, cutoff),
            )
            grouped: dict[str, dict[date, list[SecFiling]]] = {}
            for (payload,) in rows:
                entry = SecFiling.model_validate_json(payload)
                grouped.setdefault(entry.cik, {}).setdefault(entry.period, []).append(entry)
        return grouped


@lru_cache
def filings_store() -> FilingsStore:
    return FilingsStore(DATA_DIR / "filings.sqlite3")
