"""Double-entry journal entries for the fund, built from the ledger.

Every cash movement and every change in value becomes a balanced entry (debits =
credits) in a small chart of accounts. Trades are recorded at their fill value;
each day's change in market value is recorded as a fair-value adjustment, so the
investment accounts always equal the market value of the positions, and the
trial balance agrees with the statement of financial position.

Used by statements.py (the Journal Entries and Trial Balance sheets of the
month-end workbook) and by sitebuild.py (docs/journal.html, the website's
Journal tab).
"""
from __future__ import annotations

import html
import json
import sqlite3

import pandas as pd

import config

ACCOUNTS = {
    "1000": ("Cash (net of margin borrowing)", "Asset"),
    "1100": ("Investments at fair value (long positions)", "Asset"),
    "2000": ("Securities sold short at fair value", "Liability"),
    "3000": ("Net assets attributable to investors", "Equity"),
    "4000": ("Net gain (loss) on investments", "Income"),
    "4100": ("Interest income (expense)", "Income"),
    "4200": ("Simulated event desk results", "Income"),
    "5000": ("Trading costs", "Expense"),
    "5100": ("Stock borrow fees", "Expense"),
    "5200": ("Currency hedging cost", "Expense"),
    "5300": ("Operating expenses", "Expense"),
    "5400": ("Management fees", "Expense"),
    "5500": ("Performance fees", "Expense"),
}
FEE_ACCOUNT = {"interest": "4100", "borrow": "5100", "fx_hedge": "5200", "expenses": "5300",
               "mgmt_fee": "5400", "perf_fee": "5500"}
FEE_TEXT = {"interest": "Interest on cash at the Bank of Canada rate", "borrow": "Stock borrow fees on shorts",
            "fx_hedge": "Currency hedging of US-dollar positions", "expenses": "Operating expenses accrued and paid",
            "mgmt_fee": "Management fees on outside investors", "perf_fee": "Performance fees on outside investors"}


def _entry(date, memo, strategy, amounts):
    """amounts: [(account, signed amount)], + = debit, - = credit. The last line balances the rounding."""
    lines = [(a, round(float(v), 2)) for a, v in amounts[:-1] if abs(float(v)) >= 0.005]
    last = amounts[-1][0]
    lines.append((last, -round(sum(v for _, v in lines), 2)))
    if len(lines) < 2 or all(abs(v) < 0.005 for _, v in lines):
        return None
    return {"date": date, "memo": memo, "strategy": strategy,
            "lines": [{"acct": a, "name": ACCOUNTS[a][0], "dr": v if v > 0 else 0.0, "cr": -v if v < 0 else 0.0}
                      for a, v in lines if abs(v) >= 0.005]}


def entries(db: sqlite3.Connection, start: str | None = None, end: str | None = None) -> list[dict]:
    """Journal entries dated start..end (inclusive), in the order they happen each day."""
    def rows(sql, params=()):
        return pd.read_sql(sql, db, params=params)

    rng = "date >= ? AND date <= ?"
    p = (start or "0000-00-00", end or "9999-12-31")
    names = config.SLEEVE_NAMES
    inc = db.execute("SELECT value FROM meta WHERE key='inception'").fetchone()
    out_by_day: dict[str, list] = {}

    def add(d, e):
        if e:
            out_by_day.setdefault(d, []).append(e)

    if inc and p[0] <= inc[0] <= p[1]:
        add(inc[0], _entry(inc[0], f"Founder's initial capital (paper money, C${config.START_CAPITAL:,.0f})", "Fund",
                           [("1000", config.START_CAPITAL), ("3000", 0)]))
    for r in rows(f"SELECT date, kind, amount, party FROM flows WHERE {rng} ORDER BY rowid", p).itertuples():
        if r.kind == "subscription":
            add(r.date, _entry(r.date, f"Subscription from {r.party} (fictional investor, simulated)", "Fund",
                               [("1000", r.amount), ("3000", 0)]))
        else:
            add(r.date, _entry(r.date, f"Redemption paid to {r.party} (simulated)", "Fund",
                               [("3000", abs(r.amount)), ("1000", 0)]))
    fees = rows(f"SELECT date, kind, SUM(amount) AS a FROM fees_daily WHERE {rng} GROUP BY date, kind ORDER BY date", p)
    for r in fees.itertuples():
        acct = FEE_ACCOUNT.get(r.kind)
        if acct:
            add(r.date, _entry(r.date, FEE_TEXT[r.kind], "Fund", [(acct, r.a), ("1000", 0)]))
    ev = rows(f"SELECT date, ticker, sleeve, pnl FROM pnl_daily WHERE book='Event' AND {rng} ORDER BY date", p)
    for r in ev.itertuples():
        add(r.date, _entry(r.date, f"Simulated event desk result ({r.ticker.replace('EVENT ', '')}), settled in cash",
                           names.get(r.sleeve, r.sleeve), [("1000", r.pnl), ("4200", 0)]))
    tr = rows(f"SELECT date, ticker, side, shares, price, value, cost, sleeve, rule FROM trades WHERE {rng} ORDER BY id", p)
    for t in tr.itertuples():
        memo = f"{t.side.title()} {t.shares:,} {t.ticker} at {t.price:,.2f} ({t.rule.replace('_', ' ')})"
        v, c = t.value, t.cost
        legs = {"BUY": [("1100", v), ("5000", c), ("1000", 0)],
                "SELL": [("1100", -v), ("5000", c), ("1000", 0)],
                "SHORT": [("2000", -v), ("5000", c), ("1000", 0)],
                "COVER": [("2000", v), ("5000", c), ("1000", 0)]}.get(t.side)
        if legs:
            add(t.date, _entry(t.date, memo, names.get(t.sleeve, t.sleeve), legs))
    # The ledger books every XIU position as "Hedge"; a long XIU (held by global macro) is an asset, a short
    # XIU (the equity book's hedge) is a liability. Use the sign of the position held that day.
    hold = rows("SELECT date, sleeve, value FROM holdings_daily WHERE ticker=? AND date <= ? ORDER BY date",
                (config.BENCHMARK, p[1]))

    def xiu_side(d, sleeve):
        """+1 if the sleeve held XIU long on day d (or, if it sold out that day, the day before)."""
        h = hold[(hold["sleeve"] == sleeve) & (hold["date"] <= d)]
        return 1 if len(h) and h["value"].iloc[-1] > 0 else -1
    val = rows(f"SELECT date, sleeve, book, SUM(pnl) AS p FROM pnl_daily WHERE book IN ('Long','Short','Hedge') "
               f"AND {rng} GROUP BY date, sleeve, book ORDER BY date", p)
    for r in val.itertuples():
        long_side = r.book == "Long" or (r.book == "Hedge" and xiu_side(r.date, r.sleeve) > 0)
        acct = "1100" if long_side else "2000"
        what = ({"Long": "long positions", "Short": "short positions"}.get(r.book)
                or ("XIU (held long)" if long_side else "the XIU index hedge"))
        add(r.date, _entry(r.date, f"Fair-value adjustment: day's change in market value of {what}",
                           names.get(r.sleeve, r.sleeve), [(acct, r.p), ("4000", 0)]))
    out = []
    for d in sorted(out_by_day):
        for i, e in enumerate(out_by_day[d]):
            e["no"] = f"{d.replace('-', '')}-{i + 1:03d}"
            out.append(e)
    return out


def balances(es: list[dict]) -> dict[str, float]:
    """Account balances (debit positive) from a list of entries."""
    b = {a: 0.0 for a in ACCOUNTS}
    for e in es:
        for ln in e["lines"]:
            b[ln["acct"]] += ln["dr"] - ln["cr"]
    return b


def opening_entry(db: sqlite3.Connection, month_start: str) -> dict | None:
    """Balances brought forward at the start of a month (income and expenses closed into net assets)."""
    prior = entries(db, None, (pd.Timestamp(month_start) - pd.Timedelta(days=1)).strftime("%Y-%m-%d"))
    if not prior:
        return None
    b = balances(prior)
    legs = [(a, b[a]) for a in ("1000", "1100", "2000")] + [("3000", 0)]
    e = _entry(month_start, "Balances brought forward (income and expenses closed into net assets)", "Fund", legs)
    if e:
        e["no"] = f"{month_start[:7].replace('-', '')}-OPEN"
    return e


# ---------------------------------------------------------------- website tab
def page_body(db_path: str, phase: str, days: int = 15) -> str:
    """HTML for docs/journal.html: trial balance today, then the last `days` trading days of entries."""
    db = sqlite3.connect(db_path)
    try:
        es = entries(db)
        last = db.execute("SELECT MAX(date) FROM nav").fetchone()[0]
    finally:
        db.close()
    esc = html.escape
    money = lambda x: f"{x:,.2f}" if abs(x) >= 0.005 else ""          # noqa: E731
    b = balances(es)
    tb = []
    for a, (name, kind) in ACCOUNTS.items():
        v = b[a]
        if abs(v) < 0.005:
            continue
        tb.append(f"<tr><td>{a}</td><td>{esc(name)}</td><td class=ty>{kind}</td><td class=n>{money(v) if v > 0 else ''}</td>"
                  f"<td class=n>{money(-v) if v < 0 else ''}</td></tr>")
    dr = sum(v for v in b.values() if v > 0)
    cr = -sum(v for v in b.values() if v < 0)
    tb.append(f"<tr><th colspan=2>Total</th><th class=ty></th><th class=n>{dr:,.2f}</th><th class=n>{cr:,.2f}</th></tr>")
    dates = sorted({e["date"] for e in es})[-days:]
    blocks = []
    for i, d in enumerate(reversed(dates)):
        day = [e for e in es if e["date"] == d]
        rows = []
        for e in day:
            first = True
            for ln in e["lines"]:
                rows.append("<tr>" + (f"<td rowspan={len(e['lines'])}><b>{esc(e['no'])}</b><br><span class=memo>"
                                      f"{esc(e['memo'])}</span><br><span class=strat>{esc(e['strategy'])}</span></td>"
                                      if first else "")
                            + f"<td>{ln['acct']} {esc(ln['name'])}</td><td class=n>{money(ln['dr'])}</td>"
                            f"<td class=n>{money(ln['cr'])}</td></tr>")
                first = False
        tot = sum(ln["dr"] for e in day for ln in e["lines"])
        label = pd.Timestamp(d).strftime("%A, %B %-d, %Y")
        blocks.append(f"<details{' open' if i == 0 else ''}><summary>{label}: {len(day)} entries, "
                      f"C${tot:,.2f} debits = credits</summary><div class=wrap><table class=je><tr><th>Entry</th>"
                      f"<th>Account</th><th class=n>Debit</th><th class=n>Credit</th></tr>{''.join(rows)}</table>"
                      "</div></details>")
    style = ("<style>details{border-top:1px solid var(--rule);padding:10px 0}summary{cursor:pointer;font-weight:500}"
             ".je td{font-size:.86rem}.memo{color:var(--ink)}.strat{color:var(--muted);font-size:.8rem}"
             ".je td:first-child{max-width:24em}@media (max-width:600px){.ty{display:none}"
             "th,td{padding-right:8px}.je td{font-size:.8rem}}</style>")
    beta = " (beta)" if phase == "beta" else ""
    return (f"{style}<h1>Journal entries{beta}</h1><p class=sub>The fund's books in double entry, built from the "
            "ledger every trading day: every trade, fee, interest payment, simulated desk result and daily change in "
            "market value, with debits equal to credits. Trades are recorded at their opening-auction fill; each "
            "day's market move is a fair-value adjustment, so the investment accounts always equal the market value "
            f"of the positions. Last updated {esc(str(last))}. Paper fund: no real money.</p>"
            "<h2>Trial balance</h2><p class=sub>Balances since inception. Income and expense accounts are shown "
            "before closing into net assets.</p><div class=wrap><table><tr><th>Account</th><th>Name</th>"
            f"<th class=ty>Type</th><th class=n>Debit</th><th class=n>Credit</th></tr>{''.join(tb)}</table></div>"
            f"<h2>Entries for the last {len(dates)} trading day{'s' if len(dates) != 1 else ''}</h2><p class=sub>Older months are in the Excel "
            "statements (Journal Entries and Trial Balance sheets): <a href=\"https://github.com/kishan77201/"
            "maple-momentum-mock-fund-/tree/main/letters/statements\">all statements</a>.</p>" + "".join(blocks))
