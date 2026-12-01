"""SQLite ledger. Append-only by design: trades and NAV are never edited.

A multi-strategy fund keeps one database. Each strategy ("sleeve") gets a view
(`ledger.sleeve("macro", capital)`) with its own positions, cash, trades, P&L,
fees, holdings and daily NAV, tagged with the sleeve's name. The fund-level
`nav` table is the sum of the sleeves. A single-strategy fund uses sleeve "".
"""
from __future__ import annotations

import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS positions (
    sleeve TEXT NOT NULL DEFAULT '', ticker TEXT, shares INTEGER, avg_cost REAL,
    entry_date TEXT, peak_close REAL, PRIMARY KEY (sleeve, ticker));
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, ticker TEXT, side TEXT,
    shares INTEGER, price REAL, value REAL, cost REAL, rule TEXT,
    facts TEXT, rationale TEXT, sleeve TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS nav (
    date TEXT PRIMARY KEY, nav REAL, cash REAL, invested REAL, benchmark REAL);
CREATE TABLE IF NOT EXISTS sleeve_nav (
    date TEXT, sleeve TEXT, nav REAL, cash REAL, invested REAL, PRIMARY KEY (date, sleeve));
CREATE TABLE IF NOT EXISTS transfers (date TEXT, sleeve TEXT, amount REAL);
CREATE TABLE IF NOT EXISTS flows (date TEXT, kind TEXT, amount REAL, party TEXT);
CREATE TABLE IF NOT EXISTS pnl_daily (date TEXT, ticker TEXT, pnl REAL, book TEXT, sleeve TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS fees_daily (date TEXT, kind TEXT, amount REAL, sleeve TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS bench_daily (date TEXT, name TEXT, value REAL);
CREATE TABLE IF NOT EXISTS sector_bench_daily (date TEXT, sector TEXT, weight REAL, ret REAL);
CREATE TABLE IF NOT EXISTS holdings_daily (
    date TEXT, ticker TEXT, shares INTEGER, close REAL, value REAL, weight REAL, sector TEXT,
    sleeve TEXT NOT NULL DEFAULT '');
"""


def _upgrade(db: sqlite3.Connection) -> None:
    """Databases from before strategy sleeves existed: rebuild them if they hold no trades yet."""
    cols = [r[1] for r in db.execute("PRAGMA table_info(positions)")]
    if not cols or "sleeve" in cols:
        return
    if db.execute("SELECT COUNT(*) FROM trades").fetchone()[0]:
        raise RuntimeError("This ledger predates strategy sleeves and already has trades; migrate it by hand.")
    for t in ("meta", "positions", "trades", "nav", "pnl_daily", "fees_daily", "bench_daily",
              "sector_bench_daily", "holdings_daily"):
        db.execute(f"DROP TABLE IF EXISTS {t}")
    db.commit()


class Ledger:
    """The whole fund (sleeve ''), or one strategy sleeve when created through .sleeve()."""

    def __init__(self, path: str | None = None, *, _db: sqlite3.Connection | None = None,
                 sleeve: str = "", capital: float | None = None):
        if _db is None:
            self.db = sqlite3.connect(path)
            self.db.row_factory = sqlite3.Row
            _upgrade(self.db)
            self.db.executescript(SCHEMA)
        else:
            self.db = _db
        self.name = sleeve
        self.capital = capital

    def sleeve(self, name: str, capital: float | None = None) -> "Ledger":
        return Ledger(_db=self.db, sleeve=name, capital=capital)

    def _k(self, key: str) -> str:
        return f"{self.name}:{key}" if self.name else key

    # --- meta / cash ---
    def get(self, key, default=None):
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (self._k(key),)).fetchone()
        return r["value"] if r else default

    def set(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (self._k(key), str(value)))

    @property
    def cash(self) -> float:
        return float(self.get("cash", 0.0))

    @cash.setter
    def cash(self, v: float):
        self.set("cash", round(v, 2))

    # --- positions ---
    def positions(self) -> dict[str, sqlite3.Row]:
        return {r["ticker"]: r for r in self.db.execute("SELECT * FROM positions WHERE sleeve=?", (self.name,))}

    def upsert_position(self, ticker, shares, avg_cost, entry_date, peak):
        if shares == 0:
            self.db.execute("DELETE FROM positions WHERE sleeve=? AND ticker=?", (self.name, ticker))
        else:
            self.db.execute("INSERT OR REPLACE INTO positions (sleeve,ticker,shares,avg_cost,entry_date,peak_close)"
                            " VALUES (?,?,?,?,?,?)", (self.name, ticker, shares, avg_cost, entry_date, peak))

    def update_peak(self, ticker, close):
        """Track the most favourable close since entry: the high for longs, the low for shorts."""
        self.db.execute("UPDATE positions SET peak_close = CASE WHEN shares > 0 THEN MAX(peak_close, ?) "
                        "ELSE MIN(peak_close, ?) END WHERE sleeve=? AND ticker=?", (close, close, self.name, ticker))

    # --- records ---
    def add_trade(self, t: dict) -> int:
        cur = self.db.execute(
            "INSERT INTO trades (date,ticker,side,shares,price,value,cost,rule,facts,rationale,sleeve)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (t["date"], t["ticker"], t["side"], t["shares"], t["price"], t["value"],
             t["cost"], t["rule"], json.dumps(t["facts"], default=float), t.get("rationale", ""), self.name))
        return cur.lastrowid

    def set_rationale(self, trade_id: int, text: str):
        self.db.execute("UPDATE trades SET rationale=? WHERE id=?", (text, trade_id))

    def add_nav(self, date, nav, cash, invested, bench):
        if self.name:
            self.db.execute("INSERT OR REPLACE INTO sleeve_nav VALUES (?,?,?,?,?)", (date, self.name, nav, cash, invested))
        else:
            self.db.execute("INSERT INTO nav VALUES (?,?,?,?,?)", (date, nav, cash, invested, bench))

    def add_pnl(self, date, ticker, pnl, book="Long"):
        self.db.execute("INSERT INTO pnl_daily VALUES (?,?,?,?,?)", (date, ticker, pnl, book, self.name))

    def add_fee(self, date, kind, amount):
        self.db.execute("INSERT INTO fees_daily VALUES (?,?,?,?)", (date, kind, amount, self.name))

    def add_holding(self, date, ticker, shares, close, value, weight, sector):
        self.db.execute("INSERT INTO holdings_daily VALUES (?,?,?,?,?,?,?,?)",
                        (date, ticker, shares, close, value, weight, sector, self.name))

    def add_bench(self, date, name, value):
        if not self.name:                       # benchmarks belong to the fund, not to a sleeve
            self.db.execute("INSERT INTO bench_daily VALUES (?,?,?)", (date, name, value))

    def add_sector_bench(self, date, sector, weight, ret):
        if not self.name:
            self.db.execute("INSERT INTO sector_bench_daily VALUES (?,?,?,?)", (date, sector, weight, ret))

    def clear_day(self, date):
        """Remove a day's NAV and snapshots (a morning snapshot is replaced by the evening close)."""
        if self.name:
            self.db.execute("DELETE FROM sleeve_nav WHERE date=? AND sleeve=?", (date, self.name))
            self.db.execute("DELETE FROM holdings_daily WHERE date=? AND sleeve=?", (date, self.name))
        else:
            for table in ("nav", "holdings_daily", "bench_daily", "sector_bench_daily"):
                self.db.execute(f"DELETE FROM {table} WHERE date=?", (date,))

    def last_nav_date(self) -> str | None:
        r = self.db.execute("SELECT MAX(date) AS d FROM nav").fetchone()
        return r["d"]

    def commit(self):
        self.db.commit()
