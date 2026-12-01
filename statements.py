"""Month-end financial statements in Excel (letters/statements/<phase>/<YYYY-MM>.xlsx).

Laid out like an investment fund's statements under IFRS:
  1. Statement of financial position (balance sheet) at month end, with the prior month end
  2. Statement of comprehensive income (income statement) for the month and the year to date
  3. Statement of changes in net assets attributable to investors
  4. Statement of cash flows (direct method)
  5. Income and net assets by strategy
  6. Schedule of investments at month end
  7. Notes (basis of preparation, accounting policies) and checks

Every number comes from the fund's ledger. Ledger figures are blue inputs; every
subtotal, total and check is an Excel formula, so the statements add up in front
of the reader. The checks sheet ties the balance sheet, the changes in net assets
and the cash flow statement back to the ledger's own NAV and cash (difference 0).
"""
from __future__ import annotations

import json
import os
import sqlite3

import pandas as pd

import config

FONT = "Arial"
BLUE, GREEN = "0000FF", "008000"
NUM = '#,##0.00;(#,##0.00);"-"'
PCT = '0.00%;(0.00%);"-"'


# ---------------------------------------------------------------- figures from the ledger
def _q(db, sql, params=()):
    return pd.read_sql(sql, db, params=params)


def figures(db: sqlite3.Connection, month: str) -> dict | None:
    """Everything the statements need for one month, straight from the ledger."""
    nav = _q(db, "SELECT date, nav, cash FROM nav ORDER BY date")
    if nav.empty:
        return None
    m0, m1 = f"{month}-01", f"{month}-31"
    inm = nav[(nav["date"] >= m0) & (nav["date"] <= m1)]
    if inm.empty:
        return None
    prev = nav[nav["date"] < m0]
    d1 = inm["date"].iloc[-1]
    d0 = prev["date"].iloc[-1] if len(prev) else None
    y0 = f"{month[:4]}-01-01"
    inception = db.execute("SELECT value FROM meta WHERE key='inception'").fetchone()
    inception = inception[0] if inception else nav["date"].iloc[0]

    def period(a, b):                                    # (a, b] by trading date
        cond = "date > ? AND date <= ?" if a else "date <= ?"
        p = (a, b) if a else (b,)
        pnl = _q(db, f"SELECT book, sleeve, SUM(pnl) AS v FROM pnl_daily WHERE {cond} GROUP BY book, sleeve", p)
        fees = _q(db, f"SELECT kind, sleeve, SUM(amount) AS v FROM fees_daily WHERE {cond} GROUP BY kind, sleeve", p)
        tr = _q(db, f"SELECT side, sleeve, shares, price, value, cost, facts FROM trades WHERE {cond}", p)
        flows = _q(db, f"SELECT kind, SUM(amount) AS v FROM flows WHERE {cond} GROUP BY kind", p)
        realized = {}
        for _, t in tr.iterrows():
            if t["side"] not in ("SELL", "COVER"):
                continue
            f = json.loads(t["facts"] or "{}")
            r = f.get("realized_return")
            if r is None:
                continue
            avg = f.get("avg_cost") or (t["price"] / (1 + r) if t["side"] == "SELL" else t["price"] / (1 - r))
            realized[t["sleeve"]] = realized.get(t["sleeve"], 0.0) + t["shares"] * avg * r
        return {"pnl": pnl, "fees": fees, "trades": tr, "flows": flows, "realized": realized}

    def cut(df, key, val, sleeve=None):
        x = df[df[key] == val] if key in df else df.iloc[0:0]
        if sleeve is not None:
            x = x[x["sleeve"] == sleeve]
        return float(x["v"].sum()) if len(x) else 0.0

    def income(p, sleeve=None):
        tr = p["trades"] if sleeve is None else p["trades"][p["trades"]["sleeve"] == sleeve]
        trading = sum(cut(p["pnl"], "book", b, sleeve) for b in ("Long", "Short", "Hedge"))
        realized = (sum(p["realized"].values()) if sleeve is None else p["realized"].get(sleeve, 0.0))
        return {
            "realized": realized,
            "unrealized": trading - realized,
            "events": cut(p["pnl"], "book", "Event", sleeve),
            "interest": -cut(p["fees"], "kind", "interest", sleeve),     # stored as a negative fee
            "trading_costs": float(tr["cost"].sum()) if len(tr) else 0.0,
            "borrow": cut(p["fees"], "kind", "borrow", sleeve),
            "fx_hedge": cut(p["fees"], "kind", "fx_hedge", sleeve),
            "expenses": cut(p["fees"], "kind", "expenses", sleeve),
            "mgmt_fee": cut(p["fees"], "kind", "mgmt_fee", sleeve),
            "perf_fee": cut(p["fees"], "kind", "perf_fee", sleeve),
        }

    def cash_flows(p):
        tr = p["trades"]
        side = lambda s: float(tr.loc[tr["side"] == s, "value"].sum()) if len(tr) else 0.0  # noqa: E731
        i = income(p)
        return {"buys": side("BUY"), "sells": side("SELL"), "shorts": side("SHORT"), "covers": side("COVER"),
                **{k: i[k] for k in ("trading_costs", "interest", "borrow", "fx_hedge", "expenses",
                                     "mgmt_fee", "perf_fee", "events")},
                "subscriptions": cut(p["flows"], "kind", "subscription"),
                "redemptions": -cut(p["flows"], "kind", "redemption")}

    def position(date):
        if date is None:
            return {"long": 0.0, "short": 0.0, "cash": 0.0, "nav": 0.0}
        h = _q(db, "SELECT value FROM holdings_daily WHERE date=? AND sleeve != ''", (date,))
        if h.empty:
            h = _q(db, "SELECT value FROM holdings_daily WHERE date=?", (date,))
        row = nav[nav["date"] == date].iloc[0]
        return {"long": float(h.loc[h["value"] > 0, "value"].sum()), "short": float(h.loc[h["value"] < 0, "value"].sum()),
                "cash": float(row["cash"]), "nav": float(row["nav"])}

    pm = period(d0, d1)
    ydate = prev[prev["date"] < y0]["date"].iloc[-1] if len(prev[prev["date"] < y0]) else None
    py = period(ydate, d1)
    sleeves = [s for s in config.SLEEVES] if config.multi() else [""]
    sl_nav = _q(db, "SELECT sleeve, nav, cash FROM sleeve_nav WHERE date=?", (d1,)).set_index("sleeve")
    sl_prev = (_q(db, "SELECT sleeve, nav FROM sleeve_nav WHERE date=?", (d0,)).set_index("sleeve")
               if d0 else pd.DataFrame(columns=["nav"]))
    hold = _q(db, "SELECT sleeve, ticker, sector, shares, close, value FROM holdings_daily WHERE date=? "
                  "ORDER BY sleeve, value DESC", (d1,))
    if config.multi():
        hold = hold[hold["sleeve"] != ""]
    started_here = inception >= m0
    return {
        "month": month, "d0": d0, "d1": d1, "inception": inception, "started_here": started_here,
        "provisional": db.execute("SELECT value FROM meta WHERE key='provisional'").fetchone() == (d1,),
        "pos_now": position(d1), "pos_prev": position(d0),
        "inc_m": income(pm), "inc_y": income(py),
        "cf": cash_flows(pm),
        "initial": config.START_CAPITAL if started_here else 0.0,
        "initial_ytd": config.START_CAPITAL if inception >= y0 else 0.0,
        "open_nav": position(d0)["nav"], "open_nav_ytd": position(ydate)["nav"] if ydate else 0.0,
        "cf_ytd": cash_flows(py),
        "by_sleeve": {s: {**income(pm, s), "nav": float(sl_nav.loc[s, "nav"]) if s in sl_nav.index else 0.0,
                          "open": float(sl_prev.loc[s, "nav"]) if s in sl_prev.index else
                          (config.SLEEVES.get(s, 1) * config.START_CAPITAL if started_here else 0.0)}
                      for s in sleeves},
        "holdings": hold,
    }


# ---------------------------------------------------------------- workbook
def build(f: dict, path: str, phase: str) -> str:
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    thin = Side(style="thin", color="999999")
    head_fill = PatternFill("solid", fgColor="1E4A3D")

    def font(**kw):
        return Font(name=FONT, size=kw.pop("size", 10), **kw)

    def sheet(title, heading, sub):
        ws = wb.create_sheet(title)
        ws["A1"] = f"{config.FUND_NAME}" + (" (BETA)" if phase == "beta" else "")
        ws["A1"].font = font(bold=True, size=12)
        ws["A2"] = heading
        ws["A2"].font = font(bold=True, size=11)
        ws["A3"] = sub
        ws["A3"].font = font(italic=True, color="555555")
        ws.column_dimensions["A"].width = 58
        for c in "BCDEFG":
            ws.column_dimensions[c].width = 17
        ws.sheet_view.showGridLines = False
        return ws

    def header(ws, row, labels):
        for i, lab in enumerate(labels):
            c = ws.cell(row=row, column=i + 1, value=lab)
            c.font = font(bold=True, color="FFFFFF")
            c.fill = head_fill
            c.alignment = Alignment(horizontal="left" if i == 0 else "right")

    def put(ws, row, label, values, bold=False, inputs=True, top=False, fmt=NUM, note=None):
        ws.cell(row=row, column=1, value=label).font = font(bold=bold)
        for i, v in enumerate(values):
            c = ws.cell(row=row, column=i + 2, value=v)
            formula = isinstance(v, str) and v.startswith("=")
            cross = formula and "!" in v
            c.font = font(bold=bold, color=(GREEN if cross else ("000000" if formula or not inputs else BLUE)))
            c.number_format = fmt
            if top:
                c.border = Border(top=thin)
        if note:
            ws.cell(row=row, column=1).comment = Comment(note, "Maple Momentum ledger")
        return row

    period = f"for the month ended {f['d1']}" + (" (month to date)" if f["d1"] < _month_end(f["month"]) else "")
    end = f["d1"]
    prev_lab = f["d0"] or "Inception"
    p, q = f["pos_now"], f["pos_prev"]
    im, iy = f["inc_m"], f["inc_y"]

    # 1. Balance sheet ------------------------------------------------
    bs = sheet("Balance Sheet", "Statement of financial position", f"As at {end}, in Canadian dollars")
    header(bs, 5, ["", end, prev_lab])
    r = 6
    bs.cell(row=r, column=1, value="Assets").font = font(bold=True)
    put(bs, 7, "Investments at fair value (long positions)", [p["long"], q["long"]],
        note="Long positions valued at the closing price on the statement date (holdings_daily).")
    put(bs, 8, "Cash", [max(p["cash"], 0), max(q["cash"], 0)], note="Positive cash balances across all four strategies.")
    put(bs, 9, "Total assets", ["=SUM(B7:B8)", "=SUM(C7:C8)"], bold=True, top=True)
    bs.cell(row=11, column=1, value="Liabilities").font = font(bold=True)
    put(bs, 12, "Securities sold short at fair value", [-p["short"], -q["short"]],
        note="Short positions (including the XIU hedge) at the closing price: shares the fund owes back to lenders.")
    put(bs, 13, "Borrowed cash (margin loan)", [max(-p["cash"], 0), max(-q["cash"], 0)])
    put(bs, 14, "Accrued fees and expenses", [0, 0],
        note="Expenses, management fees, borrow fees and interest are charged daily in cash, so nothing is accrued. "
             "Performance fees are charged each January.")
    put(bs, 15, "Total liabilities", ["=SUM(B12:B14)", "=SUM(C12:C14)"], bold=True, top=True)
    put(bs, 17, "Net assets attributable to investors (NAV)", ["=B9-B15", "=C9-C15"], bold=True, top=True)

    # 2. Income statement ---------------------------------------------
    inc = sheet("Income Statement", "Statement of comprehensive income", f"{period[0].upper() + period[1:]}, in Canadian dollars")
    header(inc, 5, ["", "Month", "Year to date"])
    inc.cell(row=6, column=1, value="Investment income").font = font(bold=True)
    put(inc, 7, "Net realized gain (loss) on investments", [im["realized"], iy["realized"]],
        note="Gains and losses locked in by sales and short covers, against the average cost.")
    put(inc, 8, "Net change in unrealized gain (loss) on investments", [im["unrealized"], iy["unrealized"]],
        note="Mark-to-market change on positions still held (long, short and hedge). Dividends are included "
             "through dividend-adjusted prices.")
    put(inc, 9, "Interest income (expense) on cash", [im["interest"], iy["interest"]],
        note="Cash earns, and borrowed cash pays, the Bank of Canada policy rate (plus 0.5% to borrow).")
    put(inc, 10, "Simulated event desk results", [im["events"], iy["events"]],
        note="SIMULATED: results of what-if market shocks from the event desk, booked as instructed in the mandate.")
    put(inc, 11, "Total investment income (loss)", ["=SUM(B7:B10)", "=SUM(C7:C10)"], bold=True, top=True)
    inc.cell(row=13, column=1, value="Expenses").font = font(bold=True)
    put(inc, 14, "Trading costs (spreads, market impact, commissions)", [im["trading_costs"], iy["trading_costs"]])
    put(inc, 15, "Stock borrow fees on short positions", [im["borrow"], iy["borrow"]])
    put(inc, 16, "Currency hedging cost (gain)", [im["fx_hedge"], iy["fx_hedge"]],
        note="US-dollar positions hedged to C$: the gap between the US 13-week T-bill rate and the Bank of Canada rate.")
    put(inc, 17, "Operating expenses (audit, administration, legal, data)", [im["expenses"], iy["expenses"]],
        note=f"{config.OPEX_RATE:.2%} of net assets a year, charged daily.")
    put(inc, 18, "Management fees", [im["mgmt_fee"], iy["mgmt_fee"]], note="On outside investors' money only.")
    put(inc, 19, "Performance fees", [im["perf_fee"], iy["perf_fee"]], note="Charged each January above high-water marks.")
    put(inc, 20, "Total expenses", ["=SUM(B14:B19)", "=SUM(C14:C19)"], bold=True, top=True)
    put(inc, 22, "Increase (decrease) in net assets from operations", ["=B11-B20", "=C11-C20"], bold=True, top=True)

    # 3. Changes in net assets ----------------------------------------
    ch = sheet("Changes in Net Assets", "Statement of changes in net assets attributable to investors",
               f"{period[0].upper() + period[1:]}, in Canadian dollars")
    header(ch, 5, ["", "Month", "Year to date"])
    put(ch, 6, "Net assets, beginning of period", [f["open_nav"], f["open_nav_ytd"]])
    put(ch, 7, "Increase (decrease) in net assets from operations",
        ["='Income Statement'!B22", "='Income Statement'!C22"])
    put(ch, 8, "Founder's initial capital", [f["initial"], f["initial_ytd"]],
        note=f"The fund started with C${config.START_CAPITAL:,.0f} of paper (simulated) capital on {f['inception']}.")
    put(ch, 9, "Subscriptions from investors (fictional, simulated)", [f["cf"]["subscriptions"], f["cf_ytd"]["subscriptions"]])
    put(ch, 10, "Redemptions paid", [-f["cf"]["redemptions"], -f["cf_ytd"]["redemptions"]])
    put(ch, 11, "Net assets, end of period", ["=SUM(B6:B10)", "=SUM(C6:C10)"], bold=True, top=True)

    # 4. Cash flows ---------------------------------------------------
    cf, cy = f["cf"], f["cf_ytd"]
    cs = sheet("Cash Flows", "Statement of cash flows (direct method)", f"{period[0].upper() + period[1:]}, in Canadian dollars")
    header(cs, 5, ["", "Month", "Year to date"])
    cs.cell(row=6, column=1, value="Operating activities").font = font(bold=True)
    rows = [("Purchases of investments", -cf["buys"], -cy["buys"]),
            ("Proceeds from sales of investments", cf["sells"], cy["sells"]),
            ("Proceeds from short sales", cf["shorts"], cy["shorts"]),
            ("Payments to cover short sales", -cf["covers"], -cy["covers"]),
            ("Trading costs paid", -cf["trading_costs"], -cy["trading_costs"]),
            ("Interest received (paid)", cf["interest"], cy["interest"]),
            ("Stock borrow fees paid", -cf["borrow"], -cy["borrow"]),
            ("Currency hedging paid (received)", -cf["fx_hedge"], -cy["fx_hedge"]),
            ("Operating expenses paid", -cf["expenses"], -cy["expenses"]),
            ("Management and performance fees paid", -(cf["mgmt_fee"] + cf["perf_fee"]), -(cy["mgmt_fee"] + cy["perf_fee"])),
            ("Simulated event desk results settled", cf["events"], cy["events"])]
    for i, (lab, a, b) in enumerate(rows):
        put(cs, 7 + i, lab, [a, b])
    put(cs, 18, "Net cash from (used in) operating activities", ["=SUM(B7:B17)", "=SUM(C7:C17)"], bold=True, top=True)
    cs.cell(row=20, column=1, value="Financing activities").font = font(bold=True)
    put(cs, 21, "Founder's initial capital", [f["initial"], f["initial_ytd"]])
    put(cs, 22, "Subscriptions received", [cf["subscriptions"], cy["subscriptions"]])
    put(cs, 23, "Redemptions paid", [-cf["redemptions"], -cy["redemptions"]])
    put(cs, 24, "Net cash from (used in) financing activities", ["=SUM(B21:B23)", "=SUM(C21:C23)"], bold=True, top=True)
    put(cs, 26, "Net increase (decrease) in cash", ["=B18+B24", "=C18+C24"], bold=True)
    put(cs, 27, "Cash, beginning of period (net of borrowing)",
        [q["cash"], _cash_at(f, "ytd")], note="Cash at the prior month end (or the start of the year); 0 before inception.")
    put(cs, 28, "Cash, end of period (net of borrowing)", ["=B26+B27", "=C26+C27"], bold=True, top=True)

    # 5. By strategy ----------------------------------------------------
    from openpyxl.utils import get_column_letter as L
    bys = sheet("By Strategy", "Income and net assets by strategy", f"{period[0].upper() + period[1:]}, in Canadian dollars")
    names = list(f["by_sleeve"])
    S = f["by_sleeve"]
    last_col = len(names) + 2                            # the "Fund" column
    header(bys, 5, [""] + [config.SLEEVE_NAMES.get(s, s) for s in names] + ["Fund"])
    inputs = [(6, "Net assets, beginning", [S[s]["open"] for s in names]),
              (7, "Net realized gain (loss)", [S[s]["realized"] for s in names]),
              (8, "Net change in unrealized gain (loss)", [S[s]["unrealized"] for s in names]),
              (9, "Interest income (expense)", [S[s]["interest"] for s in names]),
              (10, "Simulated event results", [S[s]["events"] for s in names]),
              (11, "Trading costs", [S[s]["trading_costs"] for s in names]),
              (12, "Borrow fees", [S[s]["borrow"] for s in names]),
              (13, "Currency hedging", [S[s]["fx_hedge"] for s in names]),
              (14, "Operating expenses", [S[s]["expenses"] for s in names]),
              (15, "Management and performance fees", [S[s]["mgmt_fee"] + S[s]["perf_fee"] for s in names]),
              (17, "Net assets, end (ledger)", [S[s]["nav"] for s in names])]
    for rr, lab, vals in inputs:
        put(bys, rr, lab, vals + [f"=SUM(B{rr}:{L(last_col - 1)}{rr})"], bold=rr == 17, top=rr == 17)
    put(bys, 16, "Increase (decrease) from operations",
        [f"=SUM({L(j)}7:{L(j)}10)-SUM({L(j)}11:{L(j)}15)" for j in range(2, last_col + 1)], bold=True, top=True)
    put(bys, 18, "Transfers between strategies and new money (balancing)",
        [f"={L(j)}17-{L(j)}6-{L(j)}16" for j in range(2, last_col + 1)],
        note="Quarterly capital resets, investor subscriptions and the founder's capital at inception.")
    put(bys, 19, "Return on beginning net assets",
        [f"=IF({L(j)}6=0,0,{L(j)}16/{L(j)}6)" for j in range(2, last_col + 1)], fmt=PCT)

    # 6. Schedule of investments ----------------------------------------
    sch = sheet("Schedule of Investments", "Schedule of investments", f"As at {end}, closing prices, in the currency of listing "
                "(US-dollar positions are hedged to C$)")
    header(sch, 5, ["Holding", "Strategy", "Asset class or sector", "Shares", "Price", "Fair value", "% of net assets"])
    sch.column_dimensions["A"].width = 16
    sch.column_dimensions["C"].width = 24
    r0 = 6
    for i, h in enumerate(f["holdings"].itertuples()):
        rr = r0 + i
        vals = [h.ticker, config.SLEEVE_NAMES.get(h.sleeve, h.sleeve), h.sector, int(h.shares), float(h.close)]
        for j, v in enumerate(vals):
            c = sch.cell(row=rr, column=j + 1, value=v)
            c.font = font(color=BLUE if j >= 3 else "000000")
            if j == 3:
                c.number_format = '#,##0;(#,##0)'
            if j == 4:
                c.number_format = '#,##0.00'
        sch.cell(row=rr, column=6, value=f"=D{rr}*E{rr}").number_format = NUM
        sch.cell(row=rr, column=7, value=f"=F{rr}/'Balance Sheet'!$B$17").number_format = PCT
        for j in (6, 7):
            sch.cell(row=rr, column=j).font = font()
    rl = r0 + len(f["holdings"])
    sch.cell(row=rl + 1, column=1, value="Long positions").font = font(bold=True)
    sch.cell(row=rl + 1, column=6, value=f'=SUMIF(F{r0}:F{rl - 1},">0")')
    sch.cell(row=rl + 2, column=1, value="Short positions").font = font(bold=True)
    sch.cell(row=rl + 2, column=6, value=f'=SUMIF(F{r0}:F{rl - 1},"<0")')
    sch.cell(row=rl + 3, column=1, value="Net investments").font = font(bold=True)
    sch.cell(row=rl + 3, column=6, value=f"=F{rl + 1}+F{rl + 2}")
    for rr in (rl + 1, rl + 2, rl + 3):
        sch.cell(row=rr, column=6).number_format = NUM
        sch.cell(row=rr, column=6).font = font(bold=True)
        sch.cell(row=rr, column=7, value=f"=F{rr}/'Balance Sheet'!$B$17").number_format = PCT
    sch.freeze_panes = "A6"

    # 7. Trial balance and journal entries -------------------------------
    import journal
    tb = sheet("Trial Balance", "Trial balance", f"As at {end}, before closing income and expenses into net assets, "
               "in Canadian dollars")
    jn = sheet("Journal Entries", "Journal entries", f"{period[0].upper() + period[1:]}: every trade, fee, interest "
               "payment, simulated desk result and daily fair-value adjustment, in double entry")
    header(jn, 5, ["Entry", "Date", "Account", "Account name", "Debit", "Credit", "Description", "Strategy"])
    for col, w in zip("ABCDEFGH", (16, 11, 9, 38, 15, 15, 62, 22)):
        jn.column_dimensions[col].width = w
    r = 6
    for e in f.get("journal", []):
        for ln in e["lines"]:
            vals = [e["no"], e["date"], int(ln["acct"]), ln["name"], ln["dr"] or None, ln["cr"] or None,
                    e["memo"], e["strategy"]]
            for j, v in enumerate(vals):
                c = jn.cell(row=r, column=j + 1, value=v)
                c.font = font(color=BLUE if j in (4, 5) else "000000")
                if j in (4, 5):
                    c.number_format = NUM
            r += 1
    jlast = max(r - 1, 6)
    jn.cell(row=r + 1, column=4, value="Totals").font = font(bold=True)
    for j, col in ((5, "E"), (6, "F")):
        c = jn.cell(row=r + 1, column=j, value=f"=SUM({col}6:{col}{jlast})")
        c.font, c.number_format, c.border = font(bold=True), NUM, Border(top=thin)
    jn.cell(row=r + 2, column=4, value="Debits minus credits (must be 0)").font = font(bold=True)
    c = jn.cell(row=r + 2, column=5, value=f"=ROUND(E{r + 1}-F{r + 1},2)")
    c.font, c.number_format = font(bold=True), NUM
    jtot = r + 1
    jn.freeze_panes = "A6"

    header(tb, 5, ["Account", "Name", "Type", "Debit", "Credit"])
    tb.column_dimensions["A"].width = 10
    tb.column_dimensions["B"].width = 46
    tb.column_dimensions["C"].width = 12
    tb_row = {}
    for i, (code, (name, kind)) in enumerate(journal.ACCOUNTS.items()):
        rr = 6 + i
        tb_row[code] = rr
        tb.cell(row=rr, column=1, value=int(code)).font = font()
        tb.cell(row=rr, column=2, value=name).font = font()
        tb.cell(row=rr, column=3, value=kind).font = font()
        net = (f"SUMIF('Journal Entries'!$C$6:$C${jlast},$A{rr},'Journal Entries'!$E$6:$E${jlast})"
               f"-SUMIF('Journal Entries'!$C$6:$C${jlast},$A{rr},'Journal Entries'!$F$6:$F${jlast})")
        tb.cell(row=rr, column=4, value=f"=MAX({net},0)")
        tb.cell(row=rr, column=5, value=f"=MAX(-({net}),0)")
        for j in (4, 5):
            tb.cell(row=rr, column=j).number_format = NUM
            tb.cell(row=rr, column=j).font = font(color=GREEN)
    tl = 6 + len(journal.ACCOUNTS)
    tb.cell(row=tl, column=2, value="Totals").font = font(bold=True)
    for j, col in ((4, "D"), (5, "E")):
        c = tb.cell(row=tl, column=j, value=f"=SUM({col}6:{col}{tl - 1})")
        c.font, c.number_format, c.border = font(bold=True), NUM, Border(top=thin)
    inc_rows = [tb_row[a] for a, (_, k) in journal.ACCOUNTS.items() if k in ("Income", "Expense")]
    ni = "+".join(f"(E{x}-D{x})" for x in inc_rows)
    tb.cell(row=tl + 2, column=2, value="Net income for the period (income less expenses)").font = font(bold=True)
    c = tb.cell(row=tl + 2, column=5, value=f"={ni}")
    c.font, c.number_format = font(bold=True), NUM
    eq = tb_row["3000"]
    tb.cell(row=tl + 3, column=2, value="Net assets per books (net assets account plus net income)").font = font(bold=True)
    c = tb.cell(row=tl + 3, column=5, value=f"=E{eq}-D{eq}+E{tl + 2}")
    c.font, c.number_format = font(bold=True), NUM

    # 8. Checks ---------------------------------------------------------
    ck = sheet("Checks", "Reconciliation checks", "Each difference should be under C$1: the ledger rounds cash to the cent on every transaction")
    header(ck, 5, ["Check", "Statements", "Ledger", "Difference"])
    checks = [("Net assets: balance sheet vs ledger NAV", "='Balance Sheet'!B17", p["nav"]),
              ("Net assets: changes in net assets vs balance sheet", "='Changes in Net Assets'!B11", "='Balance Sheet'!B17"),
              ("Cash: cash flow statement vs ledger cash", "='Cash Flows'!B28", p["cash"]),
              ("Cash: cash flow statement vs balance sheet", "='Cash Flows'!B28", "='Balance Sheet'!B8-'Balance Sheet'!B13"),
              ("Investments: schedule vs balance sheet", f"='Schedule of Investments'!F{rl + 3}",
               "='Balance Sheet'!B7-'Balance Sheet'!B12"),
              ("Strategies: sum of strategy net assets vs balance sheet", f"='By Strategy'!{L(last_col)}17", "='Balance Sheet'!B17"),
              ("Journal: total debits vs total credits", f"='Journal Entries'!E{jtot}", f"='Journal Entries'!F{jtot}"),
              ("Trial balance: cash vs balance sheet", f"='Trial Balance'!D{tb_row['1000']}-'Trial Balance'!E{tb_row['1000']}",
               "='Balance Sheet'!B8-'Balance Sheet'!B13"),
              ("Trial balance: long investments vs balance sheet", f"='Trial Balance'!D{tb_row['1100']}", "='Balance Sheet'!B7"),
              ("Trial balance: securities sold short vs balance sheet", f"='Trial Balance'!E{tb_row['2000']}", "='Balance Sheet'!B12"),
              ("Trial balance: net assets per books vs balance sheet", f"='Trial Balance'!E{tl + 3}", "='Balance Sheet'!B17")]
    for i, (lab, a, b) in enumerate(checks):
        rr = 6 + i
        put(ck, rr, lab, [a, b, f"=ROUND(B{rr}-C{rr},2)"])
        ck.cell(row=rr, column=4).font = font(bold=True)
    put(ck, 18, "All checks pass", [f'=IF(SUMPRODUCT(--(ABS(D6:D16)>=1))=0,"Yes","No")'], bold=True, fmt="@")

    # Notes ------------------------------------------------------------
    nt = sheet("Notes", "Notes to the financial statements", "Unaudited. Paper fund: no real money is invested.")
    notes = [
        ("1. The fund", f"{config.FUND_NAME} is a rules-based paper hedge fund run as a learning project by Kishan "
         f"Sureshkumar. It started with C${config.START_CAPITAL:,.0f} of simulated capital on {f['inception']}. "
         + ("These statements cover the BETA, a labelled shakedown run; the official record starts on "
            f"{config.LIVE_START}." if phase == "beta" else "These statements cover the official record.")),
        ("2. Basis of preparation", "Prepared from the fund's ledger in the spirit of IFRS for investment funds "
         "(IFRS 9 and IFRS 13): investments at fair value through profit or loss, with net assets attributable to "
         "investors as the fund's equity. Unaudited and simulated; amounts in Canadian dollars."),
        ("3. Fair value", "Long and short positions are valued at the closing price on the statement date (Yahoo "
         "Finance, dividend-adjusted). US-listed positions are hedged to Canadian dollars, so they are shown at their "
         "US price with the hedging cost or gain in the income statement."),
        ("4. Trades and costs", "Trades are recorded at the market-open fill price on the trade date. Trading costs, "
         "borrow fees, interest, currency hedging, operating expenses and fees are paid in cash as they arise, so "
         "nothing is accrued at month end. Performance fees are charged each January."),
        ("5. Realized and unrealized gains", "Realized gains come from sales and short covers against average cost; "
         "the unrealized line is the rest of the investment result (mark-to-market on positions held, including "
         "dividends captured through adjusted prices)."),
        ("6. Strategies", "The fund runs four strategies on separate capital: " + ", ".join(
            f"{config.SLEEVE_NAMES[s]} {w:.0%}" for s, w in config.SLEEVES.items())
         + ". Capital is reset to these shares on the first trading day of each quarter (shown as transfers)."),
        ("7. Simulated items", "Event desk results and investor subscriptions come from simulated scenarios and "
         "fictional investors. They are labelled as such and are not real transactions."),
        ("8. Journal entries", "Every transaction is posted in double entry to a 13-account chart (cash, long "
         "investments, securities sold short, net assets, three income and six expense accounts). Trades are posted at "
         "their fill value, and each day's change in market value is a fair-value adjustment, so the trial balance "
         "agrees with the statement of financial position. Each month opens with balances brought forward, with "
         "income and expenses closed into net assets."),
        ("9. Colour code", "Blue figures come straight from the ledger; black figures are formulas; green figures "
         "link to another statement in this workbook."),
    ]
    if f["provisional"]:
        notes.append(("10. Provisional", "The last day in these statements was marked at the opening price; the "
                      "evening run replaces it with the close."))
    for i, (a, b) in enumerate(notes):
        nt.cell(row=5 + i, column=1, value=a).font = font(bold=True)
        c = nt.cell(row=5 + i, column=2, value=b)
        c.font = font()
        c.alignment = Alignment(wrap_text=True, vertical="top")
        nt.row_dimensions[5 + i].height = 66
    nt.column_dimensions["A"].width = 26
    nt.column_dimensions["B"].width = 95

    del wb["Sheet"]
    for ws in wb.worksheets:
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wb.save(path)
    return path


def _month_end(month: str) -> str:
    return (pd.Timestamp(f"{month}-01") + pd.offsets.MonthEnd(0)).strftime("%Y-%m-%d")


def _cash_at(f, which):
    return f.get("_ytd_open_cash", 0.0)


def write(db_path: str, month: str, phase: str, out_dir: str | None = None) -> str | None:
    """Build letters/statements/<phase>/<month>.xlsx from a ledger; returns the path or None."""
    db = sqlite3.connect(db_path)
    try:
        f = figures(db, month)
        if f is None:
            return None
        y0 = f"{month[:4]}-01-01"
        r = db.execute("SELECT cash FROM nav WHERE date < ? ORDER BY date DESC LIMIT 1", (y0,)).fetchone()
        f["_ytd_open_cash"] = float(r[0]) if r else 0.0
        import journal
        opening = journal.opening_entry(db, f"{month}-01")
        f["journal"] = ([opening] if opening else []) + journal.entries(db, f"{month}-01", f["d1"])
    finally:
        db.close()
    out_dir = out_dir or os.path.join(config.LETTERS_DIR, "statements", phase)
    return build(f, os.path.join(out_dir, f"{month}.xlsx"), phase)
