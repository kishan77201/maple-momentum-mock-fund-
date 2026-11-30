"""Monthly fund letter (Markdown) built from the ledger."""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

import config
from ledger import Ledger

BENCH_LABELS = {"benchmark": "XIU", "EW_TSX60": "EW TSX 60", "FCCM.NE": "FCCM", "FCCM.TO": "FCCM"}


def load_series(db) -> pd.DataFrame:
    """Daily NAV, cash and every benchmark as columns, indexed by date."""
    nav = pd.read_sql("SELECT * FROM nav ORDER BY date", db, parse_dates=["date"]).set_index("date")
    b = pd.read_sql("SELECT * FROM bench_daily", db, parse_dates=["date"])
    if not b.empty:
        nav = nav.join(b.pivot_table(index="date", columns="name", values="value"))
    return nav


def _stats(s: pd.Series) -> dict:
    s = s.dropna()
    r = s.pct_change().dropna()
    if len(r) < 2:
        return {"vol": np.nan, "sharpe": np.nan, "mdd": np.nan}
    vol = r.std() * np.sqrt(252)
    return {"vol": vol, "sharpe": (r.mean() * 252 - config.RISK_FREE_RATE) / vol if vol else np.nan,
            "mdd": (s / s.cummax() - 1).min()}


def _p(x):
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:+.2%}"


def _f(x, fmt):
    return "n/a" if x is None or (isinstance(x, float) and np.isnan(x)) else format(x, fmt)


def net_of_fees(nav: pd.Series) -> pd.Series:
    """NAV after MOCK hedge-fund fees: a 2% management fee accrued daily, and 20% of
    gains above the high-water mark, crystallized at each year end and accrued
    in between. Illustration only: the fund's real (paper) NAV is gross."""
    out, prev, net, hwm = [], config.START_CAPITAL, config.START_CAPITAL, config.START_CAPITAL
    dates = list(nav.index)
    for i, (d, g) in enumerate(nav.items()):
        net = net * (g / prev) - net * config.MOCK_MGMT_FEE / 252
        prev = g
        year_end = i + 1 == len(dates) or dates[i + 1].year != d.year
        if year_end and i + 1 < len(dates):
            fee = config.MOCK_PERF_FEE * max(0.0, net - hwm)
            net -= fee
            hwm = max(hwm, net)
            out.append(net)
        else:
            out.append(net - config.MOCK_PERF_FEE * max(0.0, net - hwm))
    return pd.Series(out, index=nav.index)


def exposures(db, date: str) -> dict:
    h = pd.read_sql("SELECT * FROM holdings_daily WHERE date=?", db, params=(date,))
    nav = pd.read_sql("SELECT nav FROM nav WHERE date=?", db, params=(date,))["nav"].iloc[0]
    hedge = h[h["ticker"] == config.BENCHMARK]["value"].sum() / nav
    stocks = h[h["ticker"] != config.BENCHMARK]
    lng = stocks[stocks["value"] > 0]["value"].sum() / nav
    sht = -stocks[stocks["value"] < 0]["value"].sum() / nav
    return {"long": lng + 0.0, "short": sht + 0.0, "hedge": -hedge + 0.0, "gross": lng + sht - hedge + 0.0,
            "net": lng - sht + hedge + 0.0}


def period_return(s: pd.Series, before, end, start_value=None) -> float:
    """Return from the last close before `before` (or the first value) to `end`."""
    s = s.dropna()
    if s.empty or end not in s.index:
        return np.nan
    prior = s[s.index < before]
    start = start_value if (prior.empty and start_value is not None) else (s.iloc[0] if prior.empty else prior.iloc[-1])
    return s.loc[end] / start - 1


def attribution(db, month: str) -> pd.DataFrame | None:
    """Daily Brinson attribution vs the equal-weight TSX 60, summed over the month.

    Allocation = (w_fund - w_bench) x (R_bench_sector - R_bench): did sector bets help?
    Selection  = w_fund x (R_fund_sector - R_bench_sector): did stock picks beat their sector?
    Cash is a 'sector' with zero return. Arithmetic sum of daily effects (approximate).
    """
    hold = pd.read_sql("SELECT date, sector, SUM(value) AS value FROM holdings_daily GROUP BY date, sector", db)
    nav = pd.read_sql("SELECT date, nav, cash FROM nav ORDER BY date", db).set_index("date")
    pnl = pd.read_sql("SELECT p.date, h.sector, SUM(p.pnl) AS pnl FROM pnl_daily p JOIN "
                      "(SELECT DISTINCT ticker, sector FROM holdings_daily) h ON p.ticker = h.ticker "
                      "GROUP BY p.date, h.sector", db)
    sb = pd.read_sql("SELECT * FROM sector_bench_daily", db)
    dates = [d for d in nav.index if d.startswith(month)]
    alloc, select = {}, {}
    for d in dates:
        i = nav.index.get_loc(d)
        if i == 0:
            continue                                    # inception day: nothing held overnight
        prev = nav.index[i - 1]
        nav_prev = nav.loc[prev, "nav"]
        hp = hold[hold["date"] == prev].set_index("sector")["value"]
        bd = sb[sb["date"] == d].set_index("sector")
        if bd.empty:
            continue
        rb = (bd["weight"] * bd["ret"]).sum()
        pd_ = pnl[pnl["date"] == d].set_index("sector")["pnl"]
        sectors = set(bd.index) | set(hp.index)
        for s in sectors:
            wp = hp.get(s, 0.0) / nav_prev
            wb = bd["weight"].get(s, 0.0)
            rbs = bd["ret"].get(s, 0.0)
            rps = pd_.get(s, 0.0) / hp[s] if s in hp.index and hp[s] else rbs
            alloc[s] = alloc.get(s, 0.0) + (wp - wb) * (rbs - rb)
            select[s] = select.get(s, 0.0) + wp * (rps - rbs)
        w_cash = nav.loc[prev, "cash"] / nav_prev
        alloc["Cash"] = alloc.get("Cash", 0.0) + w_cash * (0 - rb)
    if not alloc:
        return None
    df = pd.DataFrame({"Allocation": alloc, "Selection": select}).fillna(0.0)
    df["Total"] = df.sum(axis=1)
    return df.sort_values("Total", ascending=False)


def write_letter(ledger: Ledger, month: str, out_dir: str = config.LETTERS_DIR) -> str | None:
    db = ledger.db
    nav = load_series(db)
    if nav.empty:
        return None
    m = pd.Period(month, "M")
    in_m = nav[nav.index.to_period("M") == m]
    if in_m.empty:
        return None
    end, inception = in_m.index[-1], nav.index[0]
    upto = nav.loc[:end]
    m_start, y_start = in_m.index[0], pd.Timestamp(year=end.year, month=1, day=1)
    benches = [c for c in ("benchmark", "EW_TSX60", *config.EXTRA_BENCHMARKS) if c in nav.columns and nav[c].notna().any()]

    head = "| Period | Fund | " + " | ".join(BENCH_LABELS[c] for c in benches) + " | Fund − XIU |"
    ls = config.long_short()
    if ls:
        nav["net_fees"] = net_of_fees(nav["nav"])
        head = "| Period | Fund | After mock fees | " + " | ".join(BENCH_LABELS[c] for c in benches) + " | Fund − XIU |"
    rows = [head, "|" + " --- |" * (len(benches) + 3 + ls)]
    for label, before in [("Month", m_start), ("Year to date", y_start), ("Since inception", inception)]:
        f = period_return(nav["nav"], before, end, config.START_CAPITAL)
        bs = [period_return(nav[c], before, end) for c in benches]
        nf = [_p(period_return(nav["net_fees"], before, end, config.START_CAPITAL))] if ls else []
        rows.append(f"| {label} | {_p(f)} | " + " | ".join(nf + [_p(x) for x in bs]) + f" | {_p(f - bs[0])} |")

    risk = ["| Risk (since inception) | Fund | " + " | ".join(BENCH_LABELS[c] for c in benches) + " |",
            "|" + " --- |" * (len(benches) + 2)]
    st = [_stats(upto["nav"])] + [_stats(upto[c]) for c in benches]
    risk += [f"| Annualized volatility | " + " | ".join(_f(s["vol"], ".1%") for s in st) + " |",
             f"| Sharpe ratio (rf {config.RISK_FREE_RATE:.2%}) | " + " | ".join(_f(s["sharpe"], ".2f") for s in st) + " |",
             f"| Maximum drawdown | " + " | ".join(_f(s["mdd"], ".1%") for s in st) + " |"]
    fr, xr = upto["nav"].pct_change().dropna(), upto["benchmark"].pct_change().dropna()
    if len(fr) > 5 and xr.var():
        risk += [f"| Beta to XIU | {fr.cov(xr) / xr.var():.2f} | 1.00 |" + " |" * (len(benches) - 1),
                 f"| Correlation with XIU | {fr.corr(xr):.2f} | 1.00 |" + " |" * (len(benches) - 1)]

    trades = pd.read_sql("SELECT * FROM trades WHERE substr(date,1,7)=? ORDER BY id", db, params=(month,))
    turnover = trades["value"].sum() / in_m["nav"].mean() if not trades.empty else 0.0
    pnl = pd.read_sql("SELECT ticker, SUM(pnl) AS pnl FROM pnl_daily WHERE substr(date,1,7)=? AND ticker != '"
                      + config.BENCHMARK + "' "
                      "GROUP BY ticker ORDER BY pnl DESC", db, params=(month,))
    hold = pd.read_sql("SELECT * FROM holdings_daily WHERE date=? ORDER BY weight DESC", db,
                       params=(end.strftime("%Y-%m-%d"),))
    last = in_m.iloc[-1]
    scale = float(ledger.get("exposure_scale", 1.0))

    # mandate checks
    checks = []
    hd = pd.read_sql("SELECT * FROM holdings_daily WHERE substr(date,1,7)=?", db, params=(month,))
    over = hd[(hd["weight"] > config.TRIM_TRIGGER) & (hd["ticker"] != config.BENCHMARK)]
    if not over.empty:
        checks.append(f"- Position above {config.TRIM_TRIGGER:.0%} at a close on {over['date'].nunique()} day(s) "
                      f"({', '.join(sorted(over['ticker'].unique()))}); trimmed the next day under the trim rule.")
    if (in_m["cash"] < -0.01).any():
        checks.append("- **Breach:** cash went negative.")
    if not hd.empty:
        f0 = hd[(hd["date"] == hd["date"].min()) & (hd["ticker"] != config.BENCHMARK)]
        first = f0[f0["weight"] > 0].groupby("sector")["weight"].sum()
        limit = config.SECTOR_CAP + 4 * config.TRADE_THRESHOLD
        if (first > limit).any():
            checks.append(f"- **Breach:** a sector was above {limit:.0%} after the rebalance "
                          f"(cap {config.SECTOR_CAP:.0%} plus resize tolerance).")
    if not checks:
        checks.append("- No limit breaches this month.")

    L = [f"# {config.FUND_NAME} — Fund letter, {m.strftime('%B %Y')}", "",
         f"Inception {inception.date()} · NAV at {end.date()}: **C${last['nav']:,.2f}** "
         f"(cash C${last['cash']:,.2f}, {last['cash'] / last['nav']:.1%})"
         + (f" · volatility target running at {scale:.0%} exposure" if config.USE_VOL_TARGET else ""), "",
         "## Performance vs. benchmarks", "",
         ("As a long/short fund, the aim is a strong return per unit of risk with lower market exposure; "
          "XIU shows what the market did. " if config.long_short() else "XIU is the official benchmark. ")
         + "The equal-weight TSX 60 (EW) shows the plain equal-weighting effect; FCCM, where shown, is a live "
         "Canadian momentum ETF.", "", *rows, "", *risk, "",
         f"Turnover this month: {turnover:.1%} of average NAV · Trades: {len(trades)}", ""]

    if ls:
        x = exposures(db, end.strftime("%Y-%m-%d"))
        pnl_b = pd.read_sql("SELECT book, SUM(pnl) AS pnl FROM pnl_daily WHERE substr(date,1,7)=? GROUP BY book",
                            db, params=(month,)).set_index("book")["pnl"]
        borrow = pd.read_sql("SELECT SUM(amount) AS a FROM fees_daily WHERE kind='borrow' AND substr(date,1,7)=?",
                             db, params=(month,))["a"].iloc[0] or 0.0
        costs = trades["cost"].sum() if not trades.empty else 0.0
        L += ["## Exposure at month end", "",
              "| Long | Short (stocks) | Index hedge | Gross | Net |", "| --- | --- | --- | --- | --- |",
              f"| {x['long']:.1%} | {x['short']:.1%} | {x['hedge']:.1%} | {x['gross']:.1%} | {x['net']:+.1%} |", "",
              f"Limits: net exposure at or below {config.NET_MAX:.0%} after each rebalance (enforced with the "
              f"XIU hedge); short book targeted at {config.SHORT_BOOK:.0%} of NAV.", "",
              "## Where the month's P&L came from", "", "| Source | C$ |", "| --- | --- |"]
        for b in ("Long", "Short", "Hedge"):
            L.append(f"| {b} book | {pnl_b.get(b, 0.0):+,.0f} |")
        L += [f"| Stock-borrow fees | {-borrow:+,.0f} |", f"| Trading costs | {-costs:+,.0f} |", "",
              "Mock fees (2% management, 20% performance above a high-water mark) are shown for illustration "
              "only; the paper NAV above is before them.", ""]

    att = attribution(db, month) if not ls else None
    if att is not None:
        L += ["## Where the month's result came from (vs. equal-weight TSX 60)", "",
              "Allocation = sector bets (including cash); Selection = stock picks within sectors. "
              "Approximate: daily effects summed, before trading costs.", "",
              "| Sector | Allocation | Selection | Total |", "| --- | --- | --- | --- |"]
        L += [f"| {s} | {_p(r.Allocation)} | {_p(r.Selection)} | {_p(r.Total)} |" for s, r in att.iterrows()]
        tot = att.sum()
        L += [f"| **Total** | **{_p(tot.Allocation)}** | **{_p(tot.Selection)}** | **{_p(tot.Total)}** |", ""]

    if not pnl.empty:
        L += ["## Contributors (C$ P&L this month)", "", "| Top | P&L | Bottom | P&L |", "| --- | --- | --- | --- |"]
        top, bot = pnl.head(3).values.tolist(), pnl.tail(3).iloc[::-1].values.tolist()
        for i in range(max(len(top), len(bot))):
            a = top[i] if i < len(top) else ["", np.nan]
            b = bot[i] if i < len(bot) else ["", np.nan]
            L.append(f"| {a[0]} | {_f(a[1], ',.0f')} | {b[0]} | {_f(b[1], ',.0f')} |")
        L.append("")

    L += ["## Positions at month end", "", "| Ticker | Side | Sector | Shares | Weight |", "| --- | --- | --- | --- | --- |"]
    L += [f"| {h.ticker} | {'Hedge' if h.ticker == config.BENCHMARK else ('Long' if h.shares > 0 else 'Short')} | "
          f"{h.sector} | {abs(h.shares):,} | {h.weight:+.1%} |" for h in hold.itertuples()]
    L += ["", "## Trades and rationales", ""]
    if trades.empty:
        L.append("No trades this month.")
    for tr in trades.itertuples():
        L.append(f"- **{tr.date} · {tr.side} {tr.shares:,} {tr.ticker} @ ${tr.price:,.2f}** ({tr.rule}): {tr.rationale}")
    L += ["", "## Mandate compliance", "", *checks, "",
          "## Portfolio manager commentary", "",
          "_Write this yourself: what worked, what didn't, and why — in terms of the rules, "
          "not hindsight. Note any rule change you are considering for next month and the evidence for it._", ""]

    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{month}.md")
    with open(path, "w") as fh:
        fh.write("\n".join(L))
    return path
