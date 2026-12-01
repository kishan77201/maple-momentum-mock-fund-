"""Maple Momentum Paper Fund — command line.

  python run.py daily --stage open    # morning: trade at today's open (run after 9:30 am Toronto)
  python run.py daily                 # evening: mark the day at the close (run after the TSX close)
  python run.py backtest --start 2021-01-04 [--end 2026-11-27]
  python run.py compare  --start 2021-01-04   # test rule variants side by side
  python run.py letter --month 2027-01
  python run.py site                  # rebuild the website in docs/
  python run.py statements --month 2026-12 --db beta.db --phase beta   # Excel financial statements
  python run.py borrow                # today's stock-borrow fees and availability (Interactive Brokers)
  python run.py broker sync|fills|status   # Interactive Brokers paper account (see broker.py)
  add --demo to use synthetic prices (no internet needed), --llm for AI rationales
"""
from __future__ import annotations

import argparse
import json
import os

import numpy as np
import pandas as pd

import config
import sitebuild
import universe
from data import demo_prices, load_bars, load_prices, toronto_today
from engine import has_open, run_day
from fund import run_fund_day
from ledger import Ledger
from rationale import make_explainer
from report import write_letter


def _prices(args, start: str, end: str | None = None) -> pd.DataFrame:
    return _bars(args, start, end)[0]


def _bars(args, start: str, end: str | None = None, intraday: bool = False):
    """(closes, opens). Demo data has no opens, so demo fills fall back to the close."""
    if args.demo:
        return demo_prices(end=end or pd.Timestamp.today().strftime("%Y-%m-%d")), None
    return load_bars(start, end, intraday=intraday)


def run_backtest(prices, start, end, db, explain, opens=None) -> Ledger:
    if os.path.exists(db):
        os.remove(db)                      # backtests always start fresh
    ledger = Ledger(db)
    dates = prices.index[prices.index >= pd.Timestamp(start)]
    if end:
        dates = dates[dates <= pd.Timestamp(end)]
    for dt in dates:
        _step()(ledger, prices, dt, explain, opens)
    return ledger


def _step():
    """One trading day: the multi-strategy fund, or a single-strategy book (earlier designs)."""
    return run_fund_day if config.multi() else run_day


def summarize(ledger: Ledger) -> dict:
    nav = pd.read_sql("SELECT * FROM nav ORDER BY date", ledger.db, parse_dates=["date"]).set_index("date")
    tr = pd.read_sql("SELECT * FROM trades", ledger.db)
    h = pd.read_sql("SELECT date, value FROM holdings_daily", ledger.db)
    fees = pd.read_sql("SELECT SUM(amount) AS a FROM fees_daily WHERE kind='borrow'", ledger.db)["a"].iloc[0] or 0.0
    years = max(len(nav) / 252, 1e-9)
    r = nav["nav"].pct_change().dropna()
    br = nav["benchmark"].pct_change().dropna()
    ann = (nav["nav"].iloc[-1] / config.START_CAPITAL) ** (1 / years) - 1
    b_ann = (nav["benchmark"].iloc[-1] / nav["benchmark"].iloc[0]) ** (1 / years) - 1
    vol = r.std() * np.sqrt(252)
    beta = r.cov(br) / br.var() if br.var() else np.nan
    longs = h[h["value"] > 0].groupby("date")["value"].sum()
    shorts = -h[h["value"] < 0].groupby("date")["value"].sum()
    navd = nav.set_index(nav.index.strftime("%Y-%m-%d"))["nav"]
    gross = (longs.add(shorts, fill_value=0) / navd).dropna()
    net = (longs.sub(shorts, fill_value=0) / navd).dropna()
    return {
        "Ann. return": ann, "XIU ann. return": b_ann, "Excess / yr": ann - b_ann, "Volatility": vol,
        "Sharpe": (r.mean() * 252 - config.RISK_FREE_RATE) / vol if vol else np.nan,
        "Max drawdown": (nav["nav"] / nav["nav"].cummax() - 1).min(),
        "Beta to XIU": beta, "Avg gross": gross.mean(), "Avg net": net.mean(),
        "Turnover / yr": tr["value"].sum() / 2 / nav["nav"].mean() / years,
        "Trades / yr": len(tr) / years,
        "Stop-outs": int(tr["rule"].isin(["trailing_stop", "short_stop", "deal_break_stop"]).sum()),
        "Costs + borrow": tr["cost"].sum() + fees,
    }


def sleeve_summary(ledger: Ledger) -> list[dict]:
    """Per-strategy return series from sleeve NAVs, with capital transfers taken out."""
    sn = pd.read_sql("SELECT * FROM sleeve_nav ORDER BY date", ledger.db)
    tr = pd.read_sql("SELECT date, sleeve, SUM(amount) AS amount FROM transfers GROUP BY date, sleeve", ledger.db)
    bench = pd.read_sql("SELECT date, benchmark FROM nav ORDER BY date", ledger.db).set_index("date")["benchmark"]
    br = bench.pct_change()
    out = []
    for k, share in config.SLEEVES.items():
        s = sn[sn["sleeve"] == k].set_index("date")["nav"]
        if len(s) < 30:
            continue
        t = tr[tr["sleeve"] == k].set_index("date")["amount"].reindex(s.index).fillna(0)
        r = ((s - t) / s.shift(1) - 1).dropna()
        g = (1 + r).cumprod()
        years = len(r) / 252
        vol = r.std() * np.sqrt(252)
        out.append({"key": k, "name": config.SLEEVE_NAMES[k], "share": share,
                    "ann": g.iloc[-1] ** (1 / years) - 1, "vol": vol,
                    "sharpe": r.mean() * 252 / vol if vol else float("nan"),
                    "mdd": (g / g.cummax() - 1).min(), "corr": r.corr(br.reindex(r.index))})
    return out


def _last_closed(ledger: Ledger) -> str | None:
    """Last day marked at a real close (a morning snapshot at the open does not count)."""
    last = ledger.last_nav_date()
    if last and ledger.get("provisional") == last:
        r = ledger.db.execute("SELECT MAX(date) AS d FROM nav WHERE date < ?", (last,)).fetchone()
        return r["d"]
    return last


def _run_phase(name, db, start, end, prices, explain, letters_dir, opens=None, stage="close"):
    """Process every new trading day in [start, end) for one ledger. Returns days processed.

    stage="close" (evening): every day up to today is traded (if not already) and marked at the close.
    stage="open" (morning): finish any missed days, then trade today at the open."""
    ledger = Ledger(db)
    last = _last_closed(ledger)
    dates = prices.index[prices.index >= pd.Timestamp(start)]
    if end:
        dates = dates[dates < pd.Timestamp(end)]
    if last is not None:
        dates = dates[dates > pd.Timestamp(last)]
    todo = [(dt, "full") for dt in dates]
    today = toronto_today()
    if (stage == "open" and has_open(opens, today) and today >= pd.Timestamp(start)
            and (not end or today < pd.Timestamp(end)) and today not in dates):
        todo.append((today, "open"))
    for dt, st in todo:
        res = (run_fund_day(ledger, prices, dt, explain, opens, st, desk_phase=name) if config.multi()
               else run_day(ledger, prices, dt, explain, opens, st))
        when = "at the open, NAV marked at the open" if st == "open" else "NAV at the close"
        print(f"[{name}] {res['date']}: {res['trades']} trade(s) {when}: C${res['nav']:,.2f}"
              + (" [rebalance]" if res["rebalance"] else ""))
        if st == "open":
            continue
        if res["rebalance"] and ledger.get("inception") != res["date"]:
            prev_month = (dt - pd.offsets.MonthBegin(1)).strftime("%Y-%m")
            path = write_letter(ledger, prev_month, out_dir=letters_dir)
            if path:
                print(f"  wrote {path}")
            _statements(db, prev_month, name)
    # a beta that has ended gets a final letter and statements for its last month, once
    last_day = ledger.last_nav_date()
    if end and last_day and pd.Timestamp(end) <= prices.index[-1] and not ledger.get("final_report"):
        month = last_day[:7]
        path = write_letter(ledger, month, out_dir=letters_dir)
        if path:
            print(f"  wrote {path}")
        ledger.set("final_report", month)
        ledger.commit()
        ledger.db.close()
        _statements(db, month, name)
        return len(todo)
    ledger.db.close()
    return len(todo)


def _statements(db, month, phase):
    """Month-end balance sheet, income statement and cash flow statement (Excel)."""
    import statements
    try:
        path = statements.write(db, month, phase)
        if path:
            print(f"  wrote {path} (financial statements)")
    except Exception as e:  # noqa: BLE001  -- statements must never stop the trading run
        print(f"  WARNING: financial statements for {month} failed: {e}")


def cmd_statements(args):
    import statements
    path = statements.write(args.db, args.month, args.phase)
    print(path or f"No NAV data for {args.month}.")


def cmd_daily(args):
    explain = make_explainer(args.llm)
    start = (pd.Timestamp.today() - pd.Timedelta(days=600)).strftime("%Y-%m-%d")
    stage = getattr(args, "stage", "close")
    prices, opens = _bars(args, start, intraday=(stage == "open"))
    import broker
    opens = broker.apply_fills(opens, toronto_today())     # live mode: real broker fill prices
    live_start = args.start or config.LIVE_START
    n = 0
    if config.BETA_START and not args.start:
        n += _run_phase("beta", config.BETA_DB, config.BETA_START, live_start, prices, explain,
                        os.path.join(config.LETTERS_DIR, "beta"), opens, stage)
    n += _run_phase("live", args.db, live_start, None, prices, explain, config.LETTERS_DIR, opens, stage)
    if n == 0:
        print("Nothing new to process (before the start date, market closed, or already up to date).")
    sitebuild.build(args.db)
    print("  website updated: docs/")


def cmd_backtest(args):
    load_from = (pd.Timestamp(args.start) - pd.Timedelta(days=500)).strftime("%Y-%m-%d")
    prices, opens = _bars(args, load_from, args.end)
    ledger = run_backtest(prices, args.start, args.end, args.db, make_explainer(args.llm), opens)
    out = os.path.join(config.LETTERS_DIR, "backtest")
    nav = pd.read_sql("SELECT date FROM nav ORDER BY date", ledger.db)
    for m in sorted({d[:7] for d in nav["date"]}):
        write_letter(ledger, m, out_dir=out)
    s = summarize(ledger)
    print(f"SIMULATED backtest {nav['date'].iloc[0]} -> {nav['date'].iloc[-1]}: "
          f"{s['Ann. return']:+.1%}/yr vs XIU {s['XIU ann. return']:+.1%}/yr, max drawdown "
          f"{s['Max drawdown']:.1%}, {s['Trades / yr']:.0f} trades/yr. Letters in {out}/")


VARIANTS = [  # (name, config overrides, curve key for the HQ chart)
    ("Multi-strategy (current rules): 35/30/20/15, macro 6% vol, quant monthly", {}, "fund"),
    ("No leverage (each strategy at most 1x)", {"SLEEVE_MAX_GROSS": 1.0}, None),
    ("Equal split 25/25/25/25", {"SLEEVES": {"macro": .25, "quant": .25, "equity_ls": .25, "merger_arb": .25}}, None),
    ("Global macro only", {"SLEEVES": {"macro": 1.0}}, None),
    ("Quantitative trading only", {"SLEEVES": {"quant": 1.0}}, None),
    ("Merger arbitrage only (ETF stand-in)", {"SLEEVES": {"merger_arb": 1.0}}, None),
    ("Before 2026-11-30: quant weekly, macro 10% vol", {"QUANT_REBALANCE": "weekly", "MACRO_TARGET_VOL": 0.10}, None),
    ("Quant weekly only", {"QUANT_REBALANCE": "weekly"}, None),
    ("Macro at 10% vol only", {"MACRO_TARGET_VOL": 0.10}, None),
    ("Double costs + 2% borrow", {"COST_BPS": 20, "ETF_COST_BPS": 10, "BORROW_COST": 0.02}, None),
    ("Per-stock costs over the whole backtest (spread + impact + commissions; from 2027-01-04 live)",
     {"COST_MODEL": "liquidity", "COST_MODEL_START": "2000-01-01"}, None),
    ("Previous design: TSX long/short only", {"STRATEGY": "long_short"}, "alt"),
]


def cmd_compare(args):
    load_from = (pd.Timestamp(args.start) - pd.Timedelta(days=500)).strftime("%Y-%m-%d")
    prices, opens = _bars(args, load_from, args.end)
    explain = make_explainer(False)            # templates only: fast and free
    rows, curves = {}, {}
    sleeve_rows, sleeve_tables = None, []
    for name, overrides, curve in VARIANTS:
        saved = {k: getattr(config, k) for k in overrides}
        for k, v in overrides.items():
            setattr(config, k, v)
        try:
            ledger = run_backtest(prices, args.start, args.end, "compare_tmp.db", explain, opens)
            rows[name] = summarize(ledger)
            if args.nav_out and curve:
                curves[curve] = pd.read_sql("SELECT date, nav, benchmark FROM nav ORDER BY date", ledger.db)
            if name == VARIANTS[0][0] and config.multi():
                sleeve_rows = sleeve_summary(ledger)
            elif curve == "prop" and config.multi():
                sleeve_tables.append((name, sleeve_summary(ledger)))
            ledger.db.close()
        finally:
            for k, v in saved.items():
                setattr(config, k, v)
        print(f"  done: {name}")
    os.remove("compare_tmp.db")
    if args.nav_out and curves:
        _write_curves(curves, args.nav_out, args.start, args.demo)
    df = pd.DataFrame(rows).T
    pct = ["Ann. return", "XIU ann. return", "Excess / yr", "Volatility", "Max drawdown", "Turnover / yr",
           "Avg gross", "Avg net"]
    fmt = df.copy().astype(object)
    for c in df.columns:
        if c in pct:
            fmt[c] = df[c].map(lambda x: f"{x:.1%}")
        elif c == "Costs + borrow":
            fmt[c] = df[c].map(lambda x: f"C${x:,.0f}")
        elif c in ("Sharpe", "Beta to XIU"):
            fmt[c] = df[c].map(lambda x: f"{x:.2f}")
        else:
            fmt[c] = df[c].map(lambda x: f"{x:,.0f}")
    md = ["# Rule comparison (SIMULATED backtest)", "",
          f"Period from {args.start}{' to ' + args.end if args.end else ''}. "
          + ("Synthetic demo prices: results are meaningless. " if args.demo else "")
          + ("Index membership is point-in-time only where universe_history.csv has dated changes; "
             "earlier dates mostly use today's TSX 60 list, which flatters momentum (survivorship bias): "
             if universe.point_in_time() else
             "Backtests use today's TSX 60 list, which flatters momentum (survivorship bias): ")
          + "compare the variants with each other, not with the benchmark.", "",
          "| Variant | " + " | ".join(fmt.columns) + " |", "|" + " --- |" * (len(fmt.columns) + 1)]
    md += [f"| {name} | " + " | ".join(row) + " |" for name, row in fmt.iterrows()]
    if sleeve_rows:
        md += ["", "## Strategy by strategy (the first version above)", "",
               "Each strategy's own return on its own capital, after its costs, borrow and cash interest.", "",
               "| Strategy | Capital share | Return / yr | Volatility | Sharpe | Worst drop | Correlation with XIU |",
               "| --- | --- | --- | --- | --- | --- | --- |"]
        md += [f"| {s['name']} | {s['share']:.0%} | {s['ann']:.1%} | {s['vol']:.1%} | {s['sharpe']:.2f} | "
               f"{s['mdd']:.1%} | {s['corr']:.2f} |" for s in sleeve_rows]
    for title, rows_ in sleeve_tables:
        md += ["", f"## Strategy by strategy: {title}", "",
               "| Strategy | Capital share | Return / yr | Volatility | Sharpe | Worst drop | Correlation with XIU |",
               "| --- | --- | --- | --- | --- | --- | --- |"]
        md += [f"| {s['name']} | {s['share']:.0%} | {s['ann']:.1%} | {s['vol']:.1%} | {s['sharpe']:.2f} | "
               f"{s['mdd']:.1%} | {s['corr']:.2f} |" for s in rows_]
    path = args.out
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as fh:
        fh.write("\n".join(md) + "\n")
    print("\n".join(md))
    print(f"\nSaved to {path}. Log your decision in the mandate's rule-change table.")


def _write_curves(curves, path, start, demo):
    """Weekly growth-of-100 series for the current rules, the long-only design and XIU (for the HQ chart)."""
    live = curves.get("fund")
    lo = curves.get("alt")
    df = live.set_index("date")
    weekly = pd.to_datetime(df.index).to_series().groupby(pd.to_datetime(df.index).to_period("W")).max()
    keep = set(weekly.dt.strftime("%Y-%m-%d"))
    pts = []
    for d, r in df.iterrows():
        if d not in keep:
            continue
        p = {"date": d, "fund": round(r["nav"] / config.START_CAPITAL * 100, 2),
             "xiu": round(r["benchmark"] / df["benchmark"].iloc[0] * 100, 2)}
        if lo is not None:
            l = lo.set_index("date")
            if d in l.index:
                p["alt"] = round(l.loc[d, "nav"] / config.START_CAPITAL * 100, 2)
        pts.append(p)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as fh:
        json.dump({"label": "Simulated backtest on real prices (not real results)", "start": start,
                   "alt_label": next(n for n, _, c in VARIANTS if c == "alt"),
                   "demo": bool(demo), "series": pts}, fh)
    print(f"Saved {len(pts)} weekly points to {path}")


def cmd_desk(args):
    import desk
    if args.action == "status":
        out = desk.summary()
    elif args.action == "roll":
        out = desk.roll()
    elif args.action == "event":
        out = desk.start_event(args.kind, args.severity)
    elif args.action == "pitch":
        out = desk.hold_pitch()
    else:
        if not (args.item and args.choice):
            raise SystemExit("usage: run.py desk choose <id> <A|B|C|D>")
        out = desk.choose(args.item, args.choice)
    if isinstance(out, dict):
        out.pop("scenarios", None)
        out.pop("holdings", None)
    print(json.dumps(out, indent=1, default=float))
    sitebuild.build(config.DB_PATH)


def cmd_borrow(args):
    import costs
    from data import tickers_needed
    n = costs.fetch_borrow(tickers_needed(), toronto_today().strftime("%Y-%m-%d"))
    print(f"Saved borrow fees and availability for {n} ticker(s) to {config.BORROW_FILE}")


def cmd_broker(args):
    import broker
    if args.action == "status":
        print(json.dumps(broker.status(), indent=1, default=float))
        return
    if not broker.enabled():
        print("Broker not connected (set the IBKR_USERNAME and IBKR_PASSWORD secrets); nothing to do.")
        return
    today = toronto_today()
    if args.action == "fills":
        broker.cmd_fills(today)
        return
    start = (pd.Timestamp.today() - pd.Timedelta(days=600)).strftime("%Y-%m-%d")
    prices, opens = _bars(args, start)
    broker.cmd_sync(prices, today, make_explainer(False), opens)


def cmd_letter(args):
    path = write_letter(Ledger(args.db), args.month)
    print(path or f"No NAV data for {args.month}.")


def cmd_site(args):
    print("Built", sitebuild.build(args.db))


def main():
    ap = argparse.ArgumentParser(description=config.FUND_NAME)
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("desk", help="simulated market shocks and investor outreach")
    d.add_argument("action", choices=["status", "roll", "event", "pitch", "choose"])
    d.add_argument("item", nargs="?", help="event or pitch id (for choose)")
    d.add_argument("choice", nargs="?", help="A, B, C or D (for choose)")
    d.add_argument("--kind", help="event type, e.g. oil_crash")
    d.add_argument("--severity", choices=["mild", "moderate", "severe"])
    b = sub.add_parser("broker", help="Interactive Brokers paper account")
    b.add_argument("action", choices=["sync", "fills", "status"])
    b.add_argument("--demo", action="store_true")
    sub.add_parser("borrow", help="fetch today's stock-borrow fees and availability")
    st = sub.add_parser("statements", help="month-end financial statements (Excel)")
    st.add_argument("--month", required=True, help="YYYY-MM")
    st.add_argument("--db", default=config.DB_PATH)
    st.add_argument("--phase", default="live", choices=["live", "beta"])
    for name in ("daily", "backtest", "compare", "letter", "site"):
        p = sub.add_parser(name)
        p.add_argument("--db", default="backtest.db" if name == "backtest" else config.DB_PATH)
        p.add_argument("--demo", action="store_true", help="synthetic prices, no internet")
        p.add_argument("--llm", action="store_true", help="AI-written rationales (needs ANTHROPIC_API_KEY)")
        if name == "daily":
            p.add_argument("--start", help="override the live start date (e.g. for a demo run)")
            p.add_argument("--stage", choices=["open", "close"], default="close",
                           help="open = morning run that trades at today's open; close = evening run (default)")
        if name in ("backtest", "compare"):
            p.add_argument("--start", required=True)
            p.add_argument("--end")
        if name == "compare":
            p.add_argument("--out", default="reports/rule_comparison.md")
            p.add_argument("--nav-out", help="also save weekly growth curves (JSON) for the HQ chart")
        if name == "letter":
            p.add_argument("--month", required=True, help="YYYY-MM")
    args = ap.parse_args()
    {"daily": cmd_daily, "backtest": cmd_backtest, "compare": cmd_compare,
     "letter": cmd_letter, "site": cmd_site, "desk": cmd_desk, "borrow": cmd_borrow,
     "broker": cmd_broker, "statements": cmd_statements}[args.cmd](args)


if __name__ == "__main__":
    main()
