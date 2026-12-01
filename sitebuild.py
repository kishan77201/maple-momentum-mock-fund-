"""Builds the public website into docs/ (served by GitHub Pages):

  docs/index.html       the fund's home page (copied from site/index.html)
  docs/dashboard.html   live dashboard (holdings, trades, chart)
  docs/site.json        data the home page reads: performance, latest trade, letters
  docs/letters/*.html   monthly letters rendered from letters/*.md
"""
from __future__ import annotations

import glob
import html
import json
import os
import shutil

import numpy as np
import pandas as pd

import config
import dashboard
from ledger import Ledger
from report import exposures, load_series, net_of_fees

DOCS = "docs"
RULE_LABEL = {**{r: "Monthly rebalance" for r in ("new_long", "exit_long", "new_short", "cover_short", "resize",
                                                  "hedge", "new_position", "exit")},
              **{r: "Daily risk check" for r in ("trailing_stop", "trim", "short_stop", "short_trim")}}

LETTER_PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{title}</title>
<link href="https://fonts.googleapis.com/css2?family=Bricolage+Grotesque:opsz,wght@12..96,400;12..96,600;12..96,800&family=Source+Serif+4:opsz,wght@8..60,400;8..60,600&display=swap" rel="stylesheet">
<style>
body{{margin:0;background:#EDF1EF;color:#15202E;font:400 1.08rem/1.65 "Source Serif 4",Georgia,serif}}
main{{max-width:860px;margin:auto;padding:32px 20px 64px}}
h1,h2{{font-family:"Bricolage Grotesque",system-ui,sans-serif;letter-spacing:-.02em;line-height:1.15}}
h1{{font-size:2.2rem}} h2{{font-size:1.4rem;margin-top:2.2em}}
a{{color:#1E4A3D}} a:focus-visible{{outline:3px solid #B9852B;outline-offset:3px}}
table{{border-collapse:collapse;width:100%;background:#fff;font:15px/1.4 "Bricolage Grotesque",sans-serif;font-variant-numeric:tabular-nums}}
th,td{{border-bottom:1px solid #D6DEDA;padding:7px 10px;text-align:left}} th{{color:#5A6A70;font-weight:500}}
.wrap{{overflow-x:auto}} .back{{font:600 1rem "Bricolage Grotesque",sans-serif}}
</style></head><body><main><a class="back" href="../index.html#letters">All letters</a>
{body}</main></body></html>"""


def _pct(x):
    return f"{x:+.1%}"


def _ticket(ledger: Ledger) -> dict | None:
    r = ledger.db.execute("SELECT * FROM trades ORDER BY id DESC LIMIT 1").fetchone()
    if not r:
        return None
    f = json.loads(r["facts"])
    rule = r["rule"]
    facts = []
    if rule == "new_short" or (rule == "resize" and f.get("position") == "short"):
        facts = [("Momentum, 12 months less 1", _pct(f.get("momentum_12_1", 0))),
                 ("Rank among short candidates", f"{f.get('short_rank')} weakest of {f.get('n_short_candidates')}"),
                 ("Short weight after the trade", f"{abs(f.get('weight_after', 0)):.1%}")]
    elif rule == "hedge":
        facts = [("Net exposure before hedging", f"{f.get('net_exposure_before_hedge', 0):.0%}"),
                 ("Net exposure limit", f"{f.get('net_exposure_limit', config.NET_MAX):.0%}"),
                 ("XIU hedge after the trade", f"{abs(f.get('weight_after', 0)):.1%}")]
    elif rule == "short_stop":
        facts = [("Low close since shorting", f"${f.get('low_close_since_short', 0):,.2f}"),
                 ("Previous close", f"${f.get('prev_close', 0):,.2f}"),
                 ("Rise from the low", f"{f.get('rise_from_low', 0):.1%}")]
    elif rule in ("new_long", "new_position", "resize"):
        facts = [("Momentum, 12 months less 1", _pct(f.get("momentum_12_1", 0))),
                 ("Rank among eligible stocks", f"{f.get('eligible_rank')} of {f.get('n_eligible')}"),
                 ("Weight after the trade", f"{f.get('weight_after', 0):.1%}")]
    elif rule in ("exit", "exit_long", "cover_short"):
        facts = [("Weight before the trade", f"{f.get('weight_before', 0):.1%}")]
        if f.get("eligible_rank"):
            facts.insert(0, ("Rank among eligible stocks", f"{f['eligible_rank']} of {f.get('n_eligible')}"))
        facts.append(("Above 200-day average", "Yes" if f.get("above_200d_ma") else "No"))
    elif rule == "trailing_stop":
        facts = [("Peak close since purchase", f"${f.get('peak_close_since_purchase', 0):,.2f}"),
                 ("Previous close", f"${f.get('prev_close', 0):,.2f}"),
                 ("Drop from peak", f"{f.get('drop_from_peak', 0):.1%}")]
    elif rule == "trim":
        facts = [("Weight before the trade", f"{f.get('weight_before', 0):.1%}"),
                 ("Trim trigger", f"{config.TRIM_TRIGGER:.0%}")]
    return {"date": r["date"], "side": r["side"], "ticker": r["ticker"], "shares": r["shares"],
            "price": r["price"], "rule_label": RULE_LABEL.get(rule, rule), "facts": facts,
            "rationale": r["rationale"], "label": "Latest trade, filled at that day's opening price."}


def _letters(nav: pd.DataFrame | None, src: str = config.LETTERS_DIR, sub: str = "letters",
             label: str = "") -> list[dict]:
    import markdown

    out = []
    os.makedirs(os.path.join(DOCS, sub), exist_ok=True)
    for path in sorted(glob.glob(os.path.join(src, "????-??.md")), reverse=True):
        month = os.path.basename(path)[:-3]
        with open(path) as fh:
            md = fh.read()
        body = markdown.markdown(md, extensions=["tables"])
        body = body.replace("<table>", '<div class="wrap"><table>').replace("</table>", "</table></div>")
        title = pd.Period(month, "M").strftime("%B %Y")
        page = LETTER_PAGE.format(title=f"Maple Momentum: {label}{title} letter", body=body)
        page = page.replace('href="../index.html#letters"', f'href="{"../" * (sub.count("/") + 1)}index.html#letters"')
        with open(os.path.join(DOCS, sub, f"{month}.html"), "w") as fh:
            fh.write(page)
        summary = ""
        if nav is not None:
            m = nav[nav.index.to_period("M") == pd.Period(month, "M")]
            prior = nav[nav.index < m.index[0]] if not m.empty else nav.iloc[:0]
            if not m.empty:
                f0 = prior["nav"].iloc[-1] if not prior.empty else config.START_CAPITAL
                b0 = prior["benchmark"].iloc[-1] if not prior.empty else m["benchmark"].iloc[0]
                summary = (f"Fund {_pct(m['nav'].iloc[-1] / f0 - 1)}, "
                           f"XIU {_pct(m['benchmark'].iloc[-1] / b0 - 1)}")
        out.append({"href": f"{sub}/{month}.html", "title": label + title, "summary": summary})
    return out


def _has_nav(path: str) -> bool:
    if not os.path.exists(path):
        return False
    led = Ledger(path)
    n = led.db.execute("SELECT COUNT(*) FROM nav").fetchone()[0]
    led.db.close()
    return n > 0


def build(db_path: str = config.DB_PATH) -> str:
    """Publish the live fund if it has started, otherwise the beta, otherwise the pre-launch page."""
    os.makedirs(DOCS, exist_ok=True)
    here = os.path.dirname(os.path.abspath(__file__))
    shutil.copy(os.path.join(here, "site", "index.html"), os.path.join(DOCS, "index.html"))
    open(os.path.join(DOCS, ".nojekyll"), "w").close()

    beta_letters_dir = os.path.join(config.LETTERS_DIR, "beta")
    if _has_nav(db_path):
        phase, path = "live", db_path
    elif _has_nav(config.BETA_DB):
        phase, path = "beta", config.BETA_DB
    else:
        phase, path = "prelaunch", None

    data = {"phase": phase, "live": phase == "live", "beta_start": config.BETA_START,
            "live_start": config.LIVE_START, "letters": []}
    if path:
        ledger = Ledger(path)
        nav = load_series(ledger.db)
        dashboard.build(ledger, out=os.path.join(DOCS, "dashboard.html"), phase=phase)
        series = [{"date": d.strftime("%Y-%m-%d"), "nav": round(float(r.nav), 2),
                   "xiu": round(float(r.benchmark), 4),
                   "ew": None if "EW_TSX60" not in nav or np.isnan(r.EW_TSX60) else round(float(r.EW_TSX60), 4)}
                  for d, r in nav.iterrows()]
        nf = net_of_fees(nav["nav"])
        data.update({
            "asof": nav.index[-1].strftime("%Y-%m-%d"),
            "inception": nav.index[0].strftime("%B %d, %Y").replace(" 0", " "),
            "nav": float(nav["nav"].iloc[-1]),
            "fund_return": float(nav["nav"].iloc[-1] / config.START_CAPITAL - 1),
            "net_fees_return": float(nf.iloc[-1] / config.START_CAPITAL - 1),
            "xiu_return": float(nav["benchmark"].iloc[-1] / nav["benchmark"].iloc[0] - 1),
            "max_drawdown": float((nav["nav"] / nav["nav"].cummax() - 1).min()),
            "exposure": exposures(ledger.db, nav.index[-1].strftime("%Y-%m-%d")),
            "series": series, "latest_trade": _ticket(ledger)})
        ledger.db.close()
        if phase == "live":
            data["letters"] = _letters(nav) + _letters(None, beta_letters_dir, "letters/beta", "Beta: ")
        else:
            data["letters"] = _letters(nav, beta_letters_dir, "letters/beta", "Beta: ")
    else:
        with open(os.path.join(DOCS, "dashboard.html"), "w") as fh:
            fh.write(LETTER_PAGE.format(title="Maple Momentum: dashboard", body=(
                "<h1>The beta starts on December 1, 2026</h1><p>Long and short positions, exposure, every trade "
                "with its reason, and performance will appear here after the first trading day. The official "
                "track record starts on January 4, 2027.</p>")))
    with open(os.path.join(DOCS, "site.json"), "w") as fh:
        json.dump(data, fh)
    import hqbuild
    hqbuild.build()
    return os.path.join(DOCS, "index.html")
