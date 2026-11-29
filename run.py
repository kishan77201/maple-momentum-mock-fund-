"""Maple Momentum Paper Fund — command line.

  python run.py daily                 # process every new trading day (run after the TSX close)
  python run.py backtest --start 2021-01-04 [--end 2026-11-27]
  python run.py compare  --start 2021-01-04   # test rule variants side by side
  python run.py letter --month 2027-01
  python run.py site                  # rebuild the website in docs/
  add --demo to use synthetic prices (no internet needed), --llm for AI rationales
"""
from __future__ import annotations

import argparse
import os

import numpy as np
import pandas as pd

import config
import sitebuild
import universe
from data import demo_prices, load_prices
from engine import run_day
from ledger import Ledger
from rationale import make_explainer
from report import write_letter


def _prices(args, start: str, end: str | None = None) -> pd.DataFrame:
    if args.demo:
        return demo_prices(end=end or pd.Timestamp.today().strftime("%Y-%m-%d"))
    return load_prices(start, end)


def run_backtest(prices, start, end, db, explain) -> Ledger:
    if os.path.exists(db):
        os.remove(db)                      # backtests always start fresh
    ledger = Ledger(db)
    dates = prices.index[prices.index >= pd.Timestamp(start)]
    if end:
        dates = dates[dates <= pd.Timestamp(end)]
    for dt in dates:
        run_day(ledger, prices, dt, explain)
    return ledger


def summarize(ledger: Ledger) -> dict:
    nav = pd.read_sql("SELECT * FROM nav ORDER BY date", ledger.db, parse_dates=["date"]).set_index("date")
    tr = pd.read_sql("SELECT * FROM trades", ledger.db)
    years = max(len(nav) / 252, 1e-9)
    r = nav["nav"].pct_change().dropna()
    ann = (nav["nav"].iloc[-1] / config.START_CAPITAL) ** (1 / years) - 1
    b_ann = (nav["benchmark"].iloc[-1] / nav["benchmark"].iloc[0]) ** (1 / years) - 1
    vol = r.std() * np.sqrt(252)
    return {
        "Ann. return": ann, "XIU ann. return": b_ann, "Excess / yr": ann - b_ann, "Volatility": vol,
        "Sharpe": (r.mean() * 252 - config.RISK_FREE_RATE) / vol if vol else np.nan,
        "Max drawdown": (nav["nav"] / nav["nav"].cummax() - 1).min(),
        "Turnover / yr": tr["value"].sum() / 2 / nav["nav"].mean() / years,
        "Trades / yr": len(tr) / years,
        "Stop-outs": int((tr["rule"] == "trailing_stop").sum()),
        "Costs paid": tr["cost"].sum(),
        "Avg cash": (nav["cash"] / nav["nav"]).mean(),
    }


def cmd_daily(args):
    ledger = Ledger(args.db)
    explain = make_explainer(args.llm)
    start = (pd.Timestamp.today() - pd.Timedelta(days=600)).strftime("%Y-%m-%d")
    prices = _prices(args, start)
    last = ledger.last_nav_date()
    live_start = pd.Timestamp(args.start or config.LIVE_START)
    if last is None:          # first run: start on the first trading day on/after LIVE_START, then catch up
        dates = prices.index[prices.index >= live_start]
    else:
        dates = prices.index[prices.index > pd.Timestamp(last)]
    if last is None and len(dates) == 0:
        print(f"The fund goes live on the first trading day on or after {live_start.date()}; nothing to do yet.")
    elif len(dates) == 0:
        print("Nothing new to process (market closed or already up to date).")
    for dt in dates:
        res = run_day(ledger, prices, dt, explain)
        print(f"{res['date']}: NAV C${res['nav']:,.2f}, {res['trades']} trade(s)"
              + (" [rebalance]" if res["rebalance"] else ""))
        if res["rebalance"] and ledger.get("inception") != res["date"]:
            prev_month = (dt - pd.offsets.MonthBegin(1)).strftime("%Y-%m")
            path = write_letter(ledger, prev_month)
            if path:
                print(f"  wrote {path}")
    sitebuild.build(args.db)
    print("  website updated: docs/")


def cmd_backtest(args):
    load_from = (pd.Timestamp(args.start) - pd.Timedelta(days=500)).strftime("%Y-%m-%d")
    prices = _prices(args, load_from, args.end)
    ledger = run_backtest(prices, args.start, args.end, args.db, make_explainer(args.llm))
    out = os.path.join(config.LETTERS_DIR, "backtest")
    nav = pd.read_sql("SELECT date FROM nav ORDER BY date", ledger.db)
    for m in sorted({d[:7] for d in nav["date"]}):
        write_letter(ledger, m, out_dir=out)
    s = summarize(ledger)
    print(f"SIMULATED backtest {nav['date'].iloc[0]} -> {nav['date'].iloc[-1]}: "
          f"{s['Ann. return']:+.1%}/yr vs XIU {s['XIU ann. return']:+.1%}/yr, max drawdown "
          f"{s['Max drawdown']:.1%}, {s['Trades / yr']:.0f} trades/yr. Letters in {out}/")


VARIANTS = [
    ("Live rules: buffer 22, no stop, 10 bps", {}),
    ("With 15% trailing stop", {"USE_TRAILING_STOP": True}),
    ("No buffer (sell outside top 15)", {"BUFFER_RANK": config.N_HOLDINGS}),
    ("20 bps costs", {"COST_BPS": 20}),
    ("30 bps costs", {"COST_BPS": 30}),
    ("Stop + 30 bps costs", {"USE_TRAILING_STOP": True, "COST_BPS": 30}),
    ("Vol target 12%", {"USE_VOL_TARGET": True}),
]


def cmd_compare(args):
    load_from = (pd.Timestamp(args.start) - pd.Timedelta(days=500)).strftime("%Y-%m-%d")
    prices = _prices(args, load_from, args.end)
    explain = make_explainer(False)            # templates only: fast and free
    rows = {}
    for name, overrides in VARIANTS:
        saved = {k: getattr(config, k) for k in overrides}
        for k, v in overrides.items():
            setattr(config, k, v)
        try:
            ledger = run_backtest(prices, args.start, args.end, "compare_tmp.db", explain)
            rows[name] = summarize(ledger)
            ledger.db.close()
        finally:
            for k, v in saved.items():
                setattr(config, k, v)
        print(f"  done: {name}")
    os.remove("compare_tmp.db")
    df = pd.DataFrame(rows).T
    pct = ["Ann. return", "XIU ann. return", "Excess / yr", "Volatility", "Max drawdown", "Turnover / yr", "Avg cash"]
    fmt = df.copy().astype(object)
    for c in df.columns:
        if c in pct:
            fmt[c] = df[c].map(lambda x: f"{x:.1%}")
        elif c == "Costs paid":
            fmt[c] = df[c].map(lambda x: f"C${x:,.0f}")
        elif c == "Sharpe":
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
    path = args.out
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w") as fh:
        fh.write("\n".join(md) + "\n")
    print("\n".join(md))
    print(f"\nSaved to {path}. Log your decision in the mandate's rule-change table.")


def cmd_letter(args):
    path = write_letter(Ledger(args.db), args.month)
    print(path or f"No NAV data for {args.month}.")


def cmd_site(args):
    print("Built", sitebuild.build(args.db))


def main():
    ap = argparse.ArgumentParser(description=config.FUND_NAME)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("daily", "backtest", "compare", "letter", "site"):
        p = sub.add_parser(name)
        p.add_argument("--db", default="backtest.db" if name == "backtest" else config.DB_PATH)
        p.add_argument("--demo", action="store_true", help="synthetic prices, no internet")
        p.add_argument("--llm", action="store_true", help="AI-written rationales (needs ANTHROPIC_API_KEY)")
        if name == "daily":
            p.add_argument("--start", help="override the live start date (e.g. for a demo run)")
        if name in ("backtest", "compare"):
            p.add_argument("--start", required=True)
            p.add_argument("--end")
        if name == "compare":
            p.add_argument("--out", default="reports/rule_comparison.md")
        if name == "letter":
            p.add_argument("--month", required=True, help="YYYY-MM")
    args = ap.parse_args()
    {"daily": cmd_daily, "backtest": cmd_backtest, "compare": cmd_compare,
     "letter": cmd_letter, "site": cmd_site}[args.cmd](args)


if __name__ == "__main__":
    main()
