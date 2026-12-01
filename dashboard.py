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
    return (f'<svg viewBox="0 0 {w} {h}" role="img" aria-label="Fund vs XIU, rebased to 100">{grid}'
            f'<polyline points="{pts(bench)}" class="bench"/><polyline points="{pts(fund)}" class="fund"/>'
            f'<text x="{pad}" y="{h - 10}" class="axis">{d0}</text>'
            f'<text x="{w - pad}" y="{h - 10}" class="axis" text-anchor="end">{d1}</text></svg>')


def build(ledger: Ledger, out: str = "docs/index.html", phase: str = "live") -> str | None:
    db = ledger.db
    nav = pd.read_sql("SELECT * FROM nav ORDER BY date", db, parse_dates=["date"]).set_index("date")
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
    trades = pd.read_sql("SELECT * FROM trades ORDER BY id DESC LIMIT 25", db)
    e = html.escape

    def side(h):
        return "Hedge" if h.ticker == config.BENCHMARK else ("Long" if h.shares > 0 else "Short")
    hold = hold.assign(_o=hold.apply(lambda h: {"Long": 0, "Short": 1, "Hedge": 2}[side(h)], axis=1),
                       _a=-hold["weight"].abs()).sort_values(["_o", "_a"])
    hold_rows = "".join(f"<tr><td>{e(h.ticker)}</td><td>{side(h)}</td><td>{e(h.sector)}</td>"
                        f"<td class=n>{abs(h.shares):,}</td><td class=n>${h.close:,.2f}</td>"
                        f"<td class=n>{h.weight:+.1%}</td></tr>" for h in hold.itertuples())
    from report import exposures
    x = exposures(db, asof)
    sec = hold.assign(L=hold["weight"].clip(lower=0), S=(-hold["weight"]).clip(lower=0)).groupby("sector")[["L", "S"]].sum()
    sec["N"] = sec["L"] - sec["S"]
    sec = sec.reindex(sec["N"].abs().sort_values(ascending=False).index)
    sector_rows = "".join(f"<tr><td>{e(s)}</td><td class=n>{r.L:.1%}</td><td class=n>{r.S:.1%}</td>"
                          f"<td class=n>{r.N:+.1%}</td></tr>" for s, r in sec.iterrows())
    trade_rows = "".join(f"<tr><td>{e(t.date)}</td><td><b>{e(t.side)}</b> {t.shares:,} {e(t.ticker)} "
                         f"@ ${t.price:,.2f}</td><td>{e(t.rationale or '')}</td></tr>"
                         for t in trades.itertuples())
    cards = [("NAV", f"C${last['nav']:,.0f}"), ("Fund return", f"{f_ret:+.2%}"),
             ("XIU return", f"{b_ret:+.2%}"), ("Excess", f"{f_ret - b_ret:+.2%}"),
             ("Volatility (ann.)", "n/a" if np.isnan(vol) else f"{vol:.1%}"), ("Max drawdown", f"{mdd:.1%}"),
             ("Long / short", f"{x['long']:.0%} / {x['short'] + x['hedge']:.0%}"), ("Net exposure", f"{x['net']:+.0%}")]
    card_html = "".join(f"<div class=card><div class=k>{k}</div><div class=v>{v}</div></div>" for k, v in cards)

    page = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(config.FUND_NAME)}: live dashboard</title>
<link href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,400;12..96,600;12..96,800&display=swap" rel="stylesheet">
<style>
:root{{--ink:#15202E;--mute:#5A6A70;--line:#D6DEDA;--fund:#1E4A3D;--bench:#9AA8AE;--bg:#EDF1EF}}
body{{margin:0;font:16px/1.55 "Bricolage Grotesque",system-ui,sans-serif;color:var(--ink);background:var(--bg)}}
.back{{display:inline-block;margin-bottom:16px;color:var(--fund);font-weight:600}}
.betanote{{background:#B9852B;color:#fff;padding:10px 14px;border-radius:8px}}
a:focus-visible{{outline:3px solid #B9852B;outline-offset:3px}}
main{{max-width:960px;margin:auto;padding:24px 16px 48px}}
h1{{margin:0;font-size:26px}} h2{{font-size:17px;margin:32px 0 8px}}
.sub{{color:var(--mute);margin:4px 0 20px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px}}
.card{{background:#fff;border:1px solid var(--line);border-radius:10px;padding:12px}}
.k{{color:var(--mute);font-size:13px}} .v{{font-size:20px;font-weight:600}}
svg{{width:100%;height:auto;background:#fff;border:1px solid var(--line);border-radius:10px}}
.grid{{stroke:var(--line)}} .axis{{fill:var(--mute);font-size:11px}}
.fund{{fill:none;stroke:var(--fund);stroke-width:2.2}} .bench{{fill:none;stroke:var(--bench);stroke-width:1.8}}
.legend span{{display:inline-block;width:14px;height:3px;margin:0 6px 3px 12px;vertical-align:middle}}
table{{width:100%;border-collapse:collapse;background:#fff;border:1px solid var(--line);border-radius:10px;overflow:hidden}}
th,td{{text-align:left;padding:8px 10px;border-bottom:1px solid var(--line);vertical-align:top;font-size:14px}}
th{{color:var(--mute);font-weight:500;font-size:13px}} .n{{text-align:right;white-space:nowrap}}
.wrap{{overflow-x:auto}} footer{{color:var(--mute);font-size:13px;margin-top:32px}}
</style></head><body><main>
{'<p class=betanote><b>Beta.</b> December 2026 shakedown run on real prices; results reset on January 4, 2027.</p>' if phase == 'beta' else ''}
<a class=back href="index.html">Back to Maple Momentum</a>
<h1>{'Beta dashboard' if phase == 'beta' else 'Live dashboard'}</h1>
<p class=sub>A rules-based long/short paper hedge fund on the S&amp;P/TSX 60 with C$500,000 of simulated capital,
filled at real opening prices and marked at the close. Updated {asof}; inception {nav.index[0].date()}.</p>
<div class=cards>{card_html}</div>
<h2>Growth of 100 <span class=legend><span style="background:var(--fund)"></span>Fund
<span style="background:var(--bench)"></span>XIU</span></h2>
{_svg_chart(nav)}
<h2>Exposure by sector</h2><div class=wrap><table><tr><th>Sector</th><th class=n>Long</th><th class=n>Short</th><th class=n>Net</th></tr>{sector_rows}</table></div>
<h2>Positions</h2><div class=wrap><table><tr><th>Ticker</th><th>Side</th><th>Sector</th><th class=n>Shares</th>
<th class=n>Price</th><th class=n>Weight</th></tr>{hold_rows}</table></div>
<h2>Recent trades and why</h2><div class=wrap><table><tr><th>Date</th><th>Trade</th><th>Rationale</th></tr>
{trade_rows or '<tr><td colspan=3>No trades yet.</td></tr>'}</table></div>
<footer>Paper fund for learning: trades fill at real opening prices (Yahoo Finance) with
{config.COST_BPS:g} bps costs per trade and a {config.BORROW_COST:.0%} yearly borrow fee on shorts. The rules decide every trade; AI only writes the explanation.
Not investment advice. Managed by Kishan Sureshkumar.</footer>
</main></body></html>"""
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as fh:
        fh.write(page)
    with open(os.path.join(os.path.dirname(out), "nav.json"), "w") as fh:
        json.dump([{"date": d.strftime("%Y-%m-%d"), "nav": round(v, 2), "xiu": round(b, 4)}
                   for d, v, b in zip(nav.index, nav["nav"], nav["benchmark"])], fh)
    return out
