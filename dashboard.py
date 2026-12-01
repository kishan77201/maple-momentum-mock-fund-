"""Builds docs/index.html: a public, self-contained dashboard for GitHub Pages.

No JavaScript libraries; the chart is inline SVG drawn here in Python.
"""
from __future__ import annotations

import html
import json
import os

import numpy as np
import pandas as pd

import config
import theme
from ledger import Ledger


def _svg_chart(nav: pd.DataFrame, w=720, h=260, pad=36) -> str:
    fund = nav["nav"] / config.START_CAPITAL * 100
    bench = nav["benchmark"] / nav["benchmark"].iloc[0] * 100
    lo, hi = min(fund.min(), bench.min()), max(fund.max(), bench.max())
    span = (hi - lo) or 1
    n = max(len(nav) - 1, 1)

    def pts(s):
        return " ".join(f"{pad + i * (w - 2 * pad) / n:.1f},{h - pad - (v - lo) * (h - 2 * pad) / span:.1f}"
                        for i, v in enumerate(s))

    ticks = np.linspace(lo, hi, 5)
    grid = "".join(
        f'<line x1="{pad}" x2="{w - pad}" y1="{y:.1f}" y2="{y:.1f}" class="grid"/>'
        f'<text x="{pad - 6}" y="{y + 4:.1f}" class="axis" text-anchor="end">{v:.{1 if span < 10 else 0}f}</text>'
        for v in ticks for y in [h - pad - (v - lo) * (h - 2 * pad) / span])
    d0, d1 = nav.index[0].strftime("%b %d, %Y"), nav.index[-1].strftime("%b %d, %Y")
    return (f'<svg viewBox="0 0 {w} {h}" class="chart" role="img" aria-label="Fund vs XIU, rebased to 100">{grid}'
            f'<polyline points="{pts(bench)}" class="bench"/><polyline points="{pts(fund)}" class="fund"/>'
            f'<text x="{pad}" y="{h - 10}" class="axis">{d0}</text>'
            f'<text x="{w - pad}" y="{h - 10}" class="axis" text-anchor="end">{d1}</text></svg>')


def build(ledger: Ledger, out: str = "docs/index.html", phase: str = "live") -> str | None:
    db = ledger.db
    from report import load_series
    nav = load_series(db)
    if nav.empty:
        return None
    last = nav.iloc[-1]
    f_ret = last["nav"] / config.START_CAPITAL - 1
    b_ret = last["benchmark"] / nav["benchmark"].iloc[0] - 1
    r = nav["nav"].pct_change().dropna()
    vol = r.std() * np.sqrt(252) if len(r) > 1 else float("nan")
    mdd = (nav["nav"] / nav["nav"].cummax() - 1).min()
    asof = nav.index[-1].strftime("%Y-%m-%d")
    hold = pd.read_sql("SELECT * FROM holdings_daily WHERE date=? ORDER BY weight DESC", db, params=(asof,))
    trades = pd.read_sql("SELECT * FROM trades ORDER BY id DESC LIMIT 60", db)
    e = html.escape

    multi = config.multi()

    def side(h):
        if h.ticker == config.BENCHMARK and (not multi or h.sleeve == "equity_ls") and h.shares < 0:
            return "Hedge"
        return "Long" if h.shares > 0 else "Short"
    order = list(config.SLEEVES) if multi else [""]
    hold = hold.assign(_s=hold["sleeve"].map(lambda s: order.index(s) if s in order else 9),
                       _o=hold.apply(lambda h: {"Long": 0, "Short": 1, "Hedge": 2}[side(h)], axis=1),
                       _a=-hold["weight"].abs()).sort_values(["_s", "_o", "_a"])
    strat = (lambda h: f"<td>{e(config.SLEEVE_NAMES.get(h.sleeve, h.sleeve))}</td>") if multi else (lambda h: "")
    hold_rows = "".join(f"<tr>{strat(h)}<td>{e(h.ticker)}</td><td>{side(h)}</td><td>{e(h.sector)}</td>"
                        f"<td class=n>{abs(h.shares):,}</td><td class=n>${h.close:,.2f}</td>"
                        f"<td class='n{' neg' if h.weight < 0 else ''}'>{h.weight:+.1%}</td></tr>" for h in hold.itertuples())
    from report import exposures
    x = exposures(db, asof)
    key = "sleeve" if multi else "sector"
    wf = hold["value"] / last["aum"]                       # share of the whole fund
    sec = hold.assign(L=wf.clip(lower=0), S=(-wf).clip(lower=0)).groupby(key)[["L", "S"]].sum()
    sec["N"] = sec["L"] - sec["S"]
    sec = sec.reindex(sec["N"].abs().sort_values(ascending=False).index)
    sector_rows = "".join(f"<tr><td>{e(config.SLEEVE_NAMES.get(s, s) if multi else s)}</td><td class=n>{r.L:.1%}</td><td class=n>{r.S:.1%}</td>"
                          f"<td class=n>{r.N:+.1%}</td></tr>" for s, r in sec.iterrows())
    tstrat = (lambda t: f"<td>{e(config.SLEEVE_NAMES.get(t.sleeve, t.sleeve))}</td>") if multi else (lambda t: "")
    trade_rows = "".join(f"<tr><td style='white-space:nowrap'>{e(t.date)}</td>{tstrat(t)}<td style='white-space:nowrap'><b>{e(t.side)}</b> {t.shares:,} {e(t.ticker)} "
                         f"@ ${t.price:,.2f}</td><td>{e(t.rationale or '')}</td></tr>"
                         for t in trades.itertuples())
    cards = [("Assets", f"C${last['aum']:,.0f}"), ("Fund return", f"{f_ret:+.2%}"),
             ("XIU return", f"{b_ret:+.2%}"), ("Excess", f"{f_ret - b_ret:+.2%}"),
             ("Volatility (ann.)", "n/a" if np.isnan(vol) else f"{vol:.1%}"), ("Max drawdown", f"{mdd:.1%}"),
             ("Long / short", f"{x['long']:.0%} / {x['short'] + x['hedge']:.0%}"), ("Net exposure", f"{x['net']:+.0%}")]
    card_html = "".join(f"<div class=card><div class=k>{k}</div><div class=v>{v}</div></div>" for k, v in cards)

    body = f"""<h1>{'Beta dashboard' if phase == 'beta' else 'Live dashboard'}</h1>
<p class=sub>{'A rules-based multi-strategy paper hedge fund (global macro, quantitative trading, long/short equity, merger arbitrage)' if multi else 'A rules-based long/short paper hedge fund on the S&amp;P/TSX 60'} with C$500,000 of simulated capital,
filled at real opening prices and marked at the close. As of {pd.Timestamp(asof):%B %-d, %Y}; inception {nav.index[0]:%B %-d, %Y}.</p>
<div class=cards>{card_html}</div>
<h2>Growth of 100</h2>
<p class=legend><span style="background:var(--spruce);margin-left:0"></span>Fund<span style="background:var(--mist)"></span>XIU</p>
{_svg_chart(nav) if len(nav) > 1 else '<p class=sub>The chart appears after the second trading day.</p>'}
<h2>{'Exposure by strategy (share of the fund)' if multi else 'Exposure by sector'}</h2><div class=wrap><table><tr><th>{'Strategy' if multi else 'Sector'}</th><th class=n>Long</th><th class=n>Short</th><th class=n>Net</th></tr>{sector_rows}</table></div>
<h2>Positions</h2>{'<p class=sub>Weights are shares of each strategy&#8217;s own capital.</p>' if multi else ''}<div class=wrap><table><tr>{'<th>Strategy</th>' if multi else ''}<th>Ticker</th><th>Side</th><th>{'Asset class or sector' if multi else 'Sector'}</th><th class=n>Shares</th>
<th class=n>Price</th><th class=n>Weight</th></tr>{hold_rows}</table></div>
<h2>Recent trades and why</h2><div class=wrap><table><tr><th>Date</th>{'<th>Strategy</th>' if multi else ''}<th>Trade</th><th>Rationale</th></tr>
{trade_rows or '<tr><td colspan=4>No trades yet.</td></tr>'}</table></div>
<footer>Paper fund for learning: trades fill at real opening prices (Yahoo Finance) with
{config.COST_BPS:g} bp costs per stock trade, {config.ETF_COST_BPS:g} bp per ETF trade and a {config.BORROW_COST:.0%} yearly borrow fee on shorts until {config.COST_MODEL_START}; from then, each order pays its own bid-ask spread, market impact and Interactive Brokers commissions, and each short its own borrow fee. Cash earns the Bank of Canada rate. The rules decide every trade; AI only writes the explanation.
Not investment advice. Managed by Kishan Sureshkumar.</footer>"""
    page = theme.page(f"{config.FUND_NAME}: {'beta' if phase == 'beta' else 'live'} dashboard", body,
                      "index.html", "Fund website",
                      beta_note=("Beta: the December 2026 shakedown run on real prices. Results reset on January 4, 2027."
                                 if phase == "beta" else ""))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as fh:
        fh.write(page)
    with open(os.path.join(os.path.dirname(out), "nav.json"), "w") as fh:
        json.dump([{"date": d.strftime("%Y-%m-%d"), "nav": round(v, 2), "xiu": round(b, 4)}
                   for d, v, b in zip(nav.index, nav["nav"], nav["benchmark"])], fh)
    return out
