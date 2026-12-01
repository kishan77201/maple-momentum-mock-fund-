"""Month-end financial statements tie back to the ledger."""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import statements  # noqa: E402
from data import demo_prices  # noqa: E402
from fund import run_fund_day  # noqa: E402
from ledger import Ledger  # noqa: E402
from rationale import template  # noqa: E402

PRICES = demo_prices(end="2024-12-31")


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    path = str(tmp_path_factory.mktemp("st") / "f.db")
    led = Ledger(path)
    for d in PRICES.index[(PRICES.index >= "2023-02-01") & (PRICES.index <= "2023-04-28")]:
        run_fund_day(led, PRICES, d, template)
    led.db.close()
    return path


def _ops(i):
    income = i["realized"] + i["unrealized"] + i["interest"] + i["events"]
    return income - sum(i[k] for k in ("trading_costs", "borrow", "fx_hedge", "expenses", "mgmt_fee", "perf_fee"))


@pytest.mark.parametrize("month", ["2023-02", "2023-03", "2023-04"])
def test_statements_tie_out(db, month):
    f = statements.figures(sqlite3.connect(db), month)
    p, q = f["pos_now"], f["pos_prev"]
    assert p["long"] + p["short"] + p["cash"] == pytest.approx(p["nav"], abs=1)        # balance sheet
    ops = _ops(f["inc_m"])
    assert f["open_nav"] + ops + f["initial"] + f["cf"]["subscriptions"] == pytest.approx(p["nav"], abs=1)
    cf = f["cf"]
    net = (-cf["buys"] + cf["sells"] + cf["shorts"] - cf["covers"] - cf["trading_costs"] + cf["interest"]
           - cf["borrow"] - cf["fx_hedge"] - cf["expenses"] - cf["mgmt_fee"] - cf["perf_fee"] + cf["events"]
           + f["initial"] + cf["subscriptions"] - cf["redemptions"])
    assert q["cash"] + net == pytest.approx(p["cash"], abs=1)                           # cash flow statement
    assert sum(s["nav"] for s in f["by_sleeve"].values()) == pytest.approx(p["nav"], abs=0.01)
    if month != "2023-02":
        assert f["inc_m"]["expenses"] > 0 and f["initial"] == 0


def test_realized_gains_and_workbook(db, tmp_path):
    f = statements.figures(sqlite3.connect(db), "2023-04")
    assert f["inc_y"]["realized"] != 0                       # sales and covers have happened by April
    path = statements.write(db, "2023-04", "live", out_dir=str(tmp_path))
    from openpyxl import load_workbook
    wb = load_workbook(path)
    assert wb.sheetnames == ["Balance Sheet", "Income Statement", "Changes in Net Assets", "Cash Flows",
                             "By Strategy", "Schedule of Investments", "Trial Balance", "Journal Entries", "Checks", "Notes"]
    assert wb["Balance Sheet"]["B17"].value == "=B9-B15"
    assert wb["Changes in Net Assets"]["B7"].value == "='Income Statement'!B22"


@pytest.mark.parametrize("month", ["2023-02", "2023-03", "2023-04"])
def test_journal_balances_and_ties_to_balance_sheet(db, month):
    import journal
    con = sqlite3.connect(db)
    f = statements.figures(con, month)
    opening = journal.opening_entry(con, f"{month}-01")
    es = ([opening] if opening else []) + journal.entries(con, f"{month}-01", f["d1"])
    for e in es:                                                         # every entry balances
        assert sum(ln["dr"] for ln in e["lines"]) == pytest.approx(sum(ln["cr"] for ln in e["lines"]), abs=0.005)
    b = journal.balances(es)
    p = f["pos_now"]
    assert b["1000"] == pytest.approx(p["cash"], abs=1)
    assert b["1100"] == pytest.approx(p["long"], abs=1)
    assert -b["2000"] == pytest.approx(-p["short"], abs=1)
    equity = -sum(b[a] for a, (_, k) in journal.ACCOUNTS.items() if k in ("Equity", "Income", "Expense"))
    assert equity == pytest.approx(p["nav"], abs=1)


def test_journal_page(db):
    import journal
    html = journal.page_body(db, "live")
    assert "Trial balance" in html and "debits = credits" in html and "<details open>" in html
