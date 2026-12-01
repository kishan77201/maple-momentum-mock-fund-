"""Monthly fund letter (Markdown) built from the ledger."""
from __future__ import annotations

import os

import numpy as np
import pandas as pd

import config
from ledger import Ledger

BENCH_LABELS = {"benchmark": "XIU", "EW_TSX60": "EW TSX 60", "FCCM.NE": "FCCM", "FCCM.TO": "FCCM",
                "SIXTY_FORTY": "60/40", "DBMF": "DBMF"}


def load_series(db) -> pd.DataFrame:
    """Daily NAV, cash and every benchmark as columns, indexed by date.

    `aum` is the money actually in the fund. `nav` is the performance NAV: the value
    of the original C$500,000 if no investor money had come in or gone out (returns
    are chain-linked with each day's subscriptions taken out), so new money never
    counts as performance."""
    nav = pd.read_sql("SELECT * FROM nav ORDER BY date", db, parse_dates=["date"]).set_index("date")
    nav["aum"] = nav["nav"]
    try:
        fl = pd.read_sql("SELECT date, SUM(amount) AS amount FROM flows GROUP BY date", db, parse_dates=["date"])
    except Exception:  # noqa: BLE001  (older ledgers have no flows table)
        fl = pd.DataFrame()
    if not fl.empty and not nav.empty:
        f = fl.set_index("date")["amount"].reindex(nav.index).fillna(0.0)
        a = nav["aum"]
        r = ((a - f) / a.shift(1) - 1).fillna(a.iloc[0] / config.START_CAPITAL - 1)
        nav["nav"] = config.START_CAPITAL * (1 + r).cumprod()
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


def sleeve_stats(db) -> list[dict]:
    """Each strategy's capital, NAV, share of the fund and return since inception (capital moves taken out)."""
    sn = pd.read_sql("SELECT * FROM sleeve_nav ORDER BY date", db)
    if sn.empty:
        return []
    tr = pd.read_sql("SELECT date, sleeve, SUM(amount) AS amount FROM transfers GROUP BY date, sleeve", db)
    last = sn["date"].max()
    total = sn[sn["date"] == last]["nav"].sum()
    out = []
    for k, share in config.SLEEVES.items():
        s = sn[sn["sleeve"] == k].set_index("date")["nav"]
        if s.empty:
            continue
        t = tr[tr["sleeve"] == k].set_index("date")["amount"].reindex(s.index).fillna(0)
        base = share * config.START_CAPITAL
        r = pd.concat([pd.Series([s.iloc[0] / base - 1], index=[s.index[0]]), ((s - t) / s.shift(1) - 1).iloc[1:]])
        h = pd.read_sql("SELECT value FROM holdings_daily WHERE date=? AND sleeve=?", db, params=(last, k))["value"]
        out.append({"key": k, "name": config.SLEEVE_NAMES[k], "target_share": share,
                    "nav": float(s.iloc[-1]), "share": float(s.iloc[-1] / total) if total else 0.0,
                    "return": float((1 + r).prod() - 1),
                    "gross": float(h.abs().sum() / s.iloc[-1]) if len(h) else 0.0,
                    "net": float(h.sum() / s.iloc[-1]) if len(h) else 0.0})
    return out


def exposures(db, date: str) -> dict:
    h = pd.read_sql("SELECT * FROM holdings_daily WHERE date=?", db, params=(date,))
    nav = pd.read_sql("SELECT nav FROM nav WHERE date=?", db, params=(date,))["nav"].iloc[0]
    if config.multi():
        lng, sht = h[h["value"] > 0]["value"].sum() / nav, -h[h["value"] < 0]["value"].sum() / nav
        return {"long": lng + 0.0, "short": sht + 0.0, "hedge": 0.0, "gross": lng + sht + 0.0, "net": lng - sht + 0.0}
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


def desk_section(db, month: str) -> list[str]:
    """Simulated shocks booked and investor money that arrived this month."""
    import json as _json
    import os as _os
    out = []
    ev = pd.read_sql("SELECT ticker, SUM(pnl) AS pnl, MIN(date) AS date FROM pnl_daily WHERE book='Event' AND "
                     "substr(date,1,7)=? GROUP BY ticker", db, params=(month,))
    fl = pd.read_sql("SELECT * FROM flows WHERE substr(date,1,7)=?", db, params=(month,))
    if ev.empty and fl.empty:
        return out
    out += ["", "## Event desk and investors (simulated)", ""]
    for r in ev.itertuples():
        eid = r.ticker.replace("EVENT ", "")
        p = _os.path.join("desk", "events", f"{eid}.json")
        e = _json.load(open(p)) if _os.path.exists(p) else {}
        choice = next((c["name"] for c in e.get("choices", []) if c["key"] == e.get("choice")), e.get("choice", ""))
        out.append(f"- **{r.date}, simulated shock:** {e.get('headline', eid)} ({e.get('severity', '')}). "
                   f"The manager chose \"{choice}\"; the move {e.get('path', '')}; result C${r.pnl:+,.0f}.")
    for r in fl.itertuples():
        out.append(f"- **{r.date}, new investor (fictional):** {r.party} subscribed C${r.amount:,.0f}. New money buys in "
                   "at that day's NAV, so it does not count as performance.")
    return out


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
    multi = config.multi()
    cands = ("benchmark", "SIXTY_FORTY", *config.EXTRA_BENCHMARKS) if multi else ("benchmark", "EW_TSX60", *config.EXTRA_BENCHMARKS)
    benches = [c for c in cands if c in nav.columns and nav[c].notna().any()]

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
    if multi:
        hd = hd[hd["sleeve"] == "equity_ls"]
    over = hd[(hd["weight"] > config.TRIM_TRIGGER) & (hd["ticker"] != config.BENCHMARK)]
    if not over.empty:
        checks.append(f"- Position above {config.TRIM_TRIGGER:.0%} at a close on {over['date'].nunique()} day(s) "
                      f"({', '.join(sorted(over['ticker'].unique()))}); trimmed the next day under the trim rule.")
    if not multi and (in_m["cash"] < -0.01).any():
        checks.append("- **Breach:** cash went negative.")
    if multi:
        sg = pd.read_sql("SELECT h.date, h.sleeve, SUM(ABS(h.value)) / s.nav AS gross FROM holdings_daily h JOIN sleeve_nav s "
                         "ON s.date = h.date AND s.sleeve = h.sleeve WHERE substr(h.date,1,7)=? GROUP BY h.date, h.sleeve",
                         db, params=(month,))
        over_g = sg[sg["gross"] > config.SLEEVE_MAX_GROSS + 0.1]
        if not over_g.empty:
            checks.append(f"- Gross exposure above {config.SLEEVE_MAX_GROSS:g}x in "
                          f"{', '.join(config.SLEEVE_NAMES[s] for s in sorted(over_g['sleeve'].unique()))} on "
                          f"{over_g['date'].nunique()} day(s), from price moves between weekly rebalances.")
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
         + (f" · volatility target running at {scale:.0%} exposure" if config.USE_VOL_TARGET and not multi else ""), "",
         "## Performance vs. benchmarks", "",
         ("As a multi-strategy hedge fund, the aim is a steady return with little dependence on the stock market. "
          "XIU shows what Canadian stocks did, the 60/40 portfolio (60% XIU, 40% Canadian bonds) what a balanced "
          "investor earned, and DBMF what a live managed-futures fund earned." if multi else
          ("As a long/short fund, the aim is a strong return per unit of risk with lower market exposure; "
           "XIU shows what the market did. " if config.long_short() else "XIU is the official benchmark. ")
          + "The equal-weight TSX 60 (EW) shows the plain equal-weighting effect; FCCM, where shown, is a live "
          "Canadian momentum ETF."), "", *rows, "", *risk, "",
         f"Turnover this month: {turnover:.1%} of average NAV · Trades: {len(trades)}", ""]

    if multi:
        ss = {s["key"]: s for s in sleeve_stats(db)}
        pnl_s = pd.read_sql("SELECT sleeve, SUM(pnl) AS pnl FROM pnl_daily WHERE substr(date,1,7)=? AND book != 'Event' "
                            "GROUP BY sleeve", db, params=(month,)).set_index("sleeve")["pnl"]
        ev_s = pd.read_sql("SELECT sleeve, SUM(pnl) AS pnl FROM pnl_daily WHERE substr(date,1,7)=? AND book = 'Event' "
                           "GROUP BY sleeve", db, params=(month,)).set_index("sleeve")["pnl"]
        fee_s = pd.read_sql("SELECT sleeve, kind, SUM(amount) AS a FROM fees_daily WHERE substr(date,1,7)=? "
                            "GROUP BY sleeve, kind", db, params=(month,))
        cost_s = trades.groupby("sleeve")["cost"].sum() if not trades.empty else pd.Series(dtype=float)
        L += ["## Strategies at month end", "",
              "| Strategy | Capital | Share of fund (target) | Return since inception | Gross | Net |",
              "| --- | --- | --- | --- | --- | --- |"]
        for k in config.SLEEVES:
            s = ss.get(k)
            if s:
                L.append(f"| {s['name']} | C${s['nav']:,.0f} | {s['share']:.0%} ({s['target_share']:.0%}) | "
                         f"{_p(s['return'])} | {s['gross']:.0%} | {s['net']:+.0%} |")
        L += ["", "## Where the month's P&L came from (C$)", "",
              "| Strategy | Positions | Simulated events | Trading costs | Borrow fees | Hedging, fees and expenses | Cash interest | Total |",
              "| --- | --- | --- | --- | --- | --- | --- | --- |"]
        for k in config.SLEEVES:
            fk = fee_s[fee_s["sleeve"] == k].set_index("kind")["a"]
            pos_pnl, cst = pnl_s.get(k, 0.0), cost_s.get(k, 0.0)
            bor, intr = fk.get("borrow", 0.0), -fk.get("interest", 0.0)
            evp = ev_s.get(k, 0.0)
            oth = sum(fk.get(x, 0.0) for x in ("fx_hedge", "expenses", "mgmt_fee", "perf_fee"))
            L.append(f"| {config.SLEEVE_NAMES[k]} | {pos_pnl:+,.0f} | {evp:+,.0f} | {-cst:+,.0f} | {-bor:+,.0f} | "
                     f"{-oth:+,.0f} | {intr:+,.0f} | {pos_pnl + evp - cst - bor - oth + intr:+,.0f} |")
        L += desk_section(db, month)
        L += ["", "Capital is reset to the target shares on the first trading day of each quarter. Mock fees "
              "(2% management, 20% performance above a high-water mark) are shown for illustration only.", ""]
    elif ls:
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

    att = attribution(db, month) if not (ls or multi) else None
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

    if multi:
        L += ["## Positions at month end", "", "Weights are shares of each strategy's own capital.", "",
              "| Strategy | Ticker | Side | Asset class or sector | Shares | Weight |", "| --- | --- | --- | --- | --- | --- |"]
        L += [f"| {config.SLEEVE_NAMES.get(h.sleeve, h.sleeve)} | {h.ticker} | {'Long' if h.shares > 0 else 'Short'} | "
              f"{h.sector} | {abs(h.shares):,} | {h.weight:+.1%} |" for h in hold.sort_values(["sleeve", "weight"]).itertuples()]
    else:
        L += ["## Positions at month end", "", "| Ticker | Side | Sector | Shares | Weight |", "| --- | --- | --- | --- | --- |"]
        L += [f"| {h.ticker} | {'Hedge' if h.ticker == config.BENCHMARK else ('Long' if h.shares > 0 else 'Short')} | "
              f"{h.sector} | {abs(h.shares):,} | {h.weight:+.1%} |" for h in hold.itertuples()]
    L += ["", "## Trades and rationales", ""]
    if trades.empty:
        L.append("No trades this month.")
    for tr in trades.itertuples():
        who = f"{config.SLEEVE_NAMES.get(tr.sleeve, '')}: " if multi else ""
        L.append(f"- **{tr.date}, {who}{tr.side} {tr.shares:,} {tr.ticker} at ${tr.price:,.2f}** ({tr.rule}): {tr.rationale}")
    L += ["", "## Mandate compliance", "", *checks, "",
          "## Portfolio manager commentary", "",
          "_Write this yourself: what worked, what didn't, and why — in terms of the rules, "
          "not hindsight. Note any rule change you are considering for next month and the evidence for it._", ""]

    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{month}.md")
    with open(path, "w") as fh:
        fh.write("\n".join(L))
    return path
