"""SQLite ledger. Append-only by design: trades and NAV are never edited."""
from __future__ import annotations

import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS positions (
    ticker TEXT PRIMARY KEY, shares INTEGER, avg_cost REAL,
    entry_date TEXT, peak_close REAL);
CREATE TABLE IF NOT EXISTS trades (
    id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, ticker TEXT, side TEXT,
    shares INTEGER, price REAL, value REAL, cost REAL, rule TEXT,
    facts TEXT, rationale TEXT);
CREATE TABLE IF NOT EXISTS nav (
    date TEXT PRIMARY KEY, nav REAL, cash REAL, invested REAL, benchmark REAL);
CREATE TABLE IF NOT EXISTS pnl_daily (date TEXT, ticker TEXT, pnl REAL, book TEXT);
CREATE TABLE IF NOT EXISTS fees_daily (date TEXT, kind TEXT, amount REAL);
CREATE TABLE IF NOT EXISTS bench_daily (date TEXT, name TEXT, value REAL);
CREATE TABLE IF NOT EXISTS sector_bench_daily (date TEXT, sector TEXT, weight REAL, ret REAL);
CREATE TABLE IF NOT EXISTS holdings_daily (
    date TEXT, ticker TEXT, shares INTEGER, close REAL, value REAL, weight REAL, sector TEXT);
"""


class Ledger:
    def __init__(self, path: str):
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    # --- meta / cash ---
    def get(self, key, default=None):
        r = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def set(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?,?)", (key, str(value)))

    @property
    def cash(self) -> float:
        return float(self.get("cash", 0.0))

    @cash.setter
    def cash(self, v: float):
        self.set("cash", round(v, 2))

    # --- positions ---
    def positions(self) -> dict[str, sqlite3.Row]:
        return {r["ticker"]: r for r in self.db.execute("SELECT * FROM positions")}

    def upsert_position(self, ticker, shares, avg_cost, entry_date, peak):
        if shares == 0:
            self.db.execute("DELETE FROM positions WHERE ticker=?", (ticker,))
        else:
            self.db.execute("INSERT OR REPLACE INTO positions VALUES (?,?,?,?,?)",
                            (ticker, shares, avg_cost, entry_date, peak))

    def update_peak(self, ticker, close):
        """Track the most favourable close since entry: the high for longs, the low for shorts."""
        self.db.execute("UPDATE positions SET peak_close = CASE WHEN shares > 0 THEN MAX(peak_close, ?) "
                        "ELSE MIN(peak_close, ?) END WHERE ticker=?", (close, close, ticker))

    # --- records ---
    def add_trade(self, t: dict) -> int:
        cur = self.db.execute(
            "INSERT INTO trades (date,ticker,side,shares,price,value,cost,rule,facts,rationale)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (t["date"], t["ticker"], t["side"], t["shares"], t["price"], t["value"],
             t["cost"], t["rule"], json.dumps(t["facts"], default=float), t.get("rationale", "")))
        return cur.lastrowid

    def set_rationale(self, trade_id: int, text: str):
        self.db.execute("UPDATE trades SET rationale=? WHERE id=?", (text, trade_id))

    def add_nav(self, date, nav, cash, invested, bench):
        self.db.execute("INSERT INTO nav VALUES (?,?,?,?,?)", (date, nav, cash, invested, bench))

    def add_pnl(self, date, ticker, pnl, book="Long"):
        self.db.execute("INSERT INTO pnl_daily VALUES (?,?,?,?)", (date, ticker, pnl, book))

    def add_fee(self, date, kind, amount):
        self.db.execute("INSERT INTO fees_daily VALUES (?,?,?)", (date, kind, amount))

    def add_holding(self, date, ticker, shares, close, value, weight, sector):
        self.db.execute("INSERT INTO holdings_daily VALUES (?,?,?,?,?,?,?)",
                        (date, ticker, shares, close, value, weight, sector))

    def add_bench(self, date, name, value):
        self.db.execute("INSERT INTO bench_daily VALUES (?,?,?)", (date, name, value))

    def add_sector_bench(self, date, sector, weight, ret):
        self.db.execute("INSERT INTO sector_bench_daily VALUES (?,?,?,?)", (date, sector, weight, ret))

    def last_nav_date(self) -> str | None:
        r = self.db.execute("SELECT MAX(date) AS d FROM nav").fetchone()
        return r["d"]

    def commit(self):
        self.db.commit()
