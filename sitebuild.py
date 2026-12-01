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
import theme
from ledger import Ledger
from report import exposures, load_series, net_of_fees, sleeve_stats

DOCS = "docs"
RULE_LABEL = {**{r: "Weekly global macro rebalance" for r in ("macro_open", "macro_resize", "macro_close")},
              **{r: "Monthly trend rebalance" for r in ("trend_open", "trend_resize", "trend_close")},
              **{r: "Merger arbitrage" for r in ("deal_entry", "deal_resize", "deal_exit", "arb_etf")},
              "deal_break_stop": "Merger arbitrage risk check", "gross_trim": "Daily risk check", "short_recall": "Stock loan recall",
              **{r: "Monthly rebalance" for r in ("new_long", "exit_long", "new_short", "cover_short", "resize",
                                                  "hedge", "new_position", "exit")},
              **{r: "Daily risk check" for r in ("trailing_stop", "trim", "short_stop", "short_trim")}}

def letter_page(title: str, body: str, home: str) -> str:
    return theme.page(title, f"<article>{body}</article>", f"{home}#latest", "All letters and updates", home)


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
    elif rule.startswith("trend_"):
        facts = [("Trend signal (-1 to +1)", f"{f.get('trend_signal', 0):+.2f}"),
                 ("12-month return", _pct(f.get("return_12m", 0))),
                 ("Weight in the quant book", f"{f.get('target_weight', 0):+.1%}")]
    elif rule.startswith("macro_"):
        g = f.get("signals") or {}
        facts = [("Growth / inflation signals", f"{g.get('growth', 0):+.2f} / {g.get('inflation', 0):+.2f}"),
                 ("Tilt for this asset", f"{f.get('macro_tilt', 0):+.2f}"),
                 ("Weight in the macro book", f"{f.get('target_weight', 0):+.1%}")]
    elif rule in ("deal_entry", "deal_resize"):
        facts = [("Deal", f.get("deal", "")), ("Spread to the offer", f"{f.get('gross_spread', 0):.1%}"),
                 ("Expected close", f.get("expected_close") or "not given")]
    elif rule == "trim":
        facts = [("Weight before the trade", f"{f.get('weight_before', 0):.1%}"),
                 ("Trim trigger", f"{config.TRIM_TRIGGER:.0%}")]
    return {"date": r["date"], "side": r["side"], "ticker": r["ticker"], "shares": r["shares"],
            "price": r["price"], "rule_label": RULE_LABEL.get(rule, rule), "facts": facts,
            "rationale": r["rationale"], "label": "Latest trade, filled at that day's opening price.",
            "strategy": config.SLEEVE_NAMES.get(r["sleeve"], "") if "sleeve" in r.keys() else ""}


def _risk(ledger: Ledger, nav: pd.DataFrame) -> dict | None:
    """1-day value at risk and real-crisis stress tests on today's positions."""
    try:
        import replay
        from data import _read_cache
        px = _read_cache()
        last = nav.index[-1].strftime("%Y-%m-%d")
        h = pd.read_sql("SELECT ticker, value, sleeve FROM holdings_daily WHERE date=?", ledger.db,
                        params=(last,)).to_dict("records")
        if px is None or not h:
            return None
        aum = float(nav["aum"].iloc[-1])
        return {"asof": last, **replay.value_at_risk(h, aum, px), "stress": replay.stress_tests(h, aum, px)}
    except Exception as e:  # noqa: BLE001  (risk figures are a report; never let them stop the site)
        print(f"  risk figures skipped: {e}")
        return None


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
        page = letter_page(f"Maple Momentum: {label}{title} letter", body, "../" * (sub.count("/") + 1) + "index.html")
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
        published = (pd.Period(month, "M") + 1).start_time.strftime("%Y-%m-%d")
        out.append({"href": f"{sub}/{month}.html", "title": label + title + " letter", "summary": summary,
                    "date": published})
    return out


def _has_nav(path: str) -> bool:
    if not os.path.exists(path):
        return False
    led = Ledger(path)
    n = led.db.execute("SELECT COUNT(*) FROM nav").fetchone()[0]
    led.db.close()
    return n > 0


def _journal_page(path: str | None, phase: str) -> None:
    """docs/journal.html: the Journal tab (double-entry journal entries and trial balance)."""
    import journal
    if path:
        body = journal.page_body(path, phase)
    else:
        body = ("<h1>Journal entries</h1><p class=sub>The fund's double-entry journal and trial balance appear here "
                "after the first trades.</p>")
    note = ("Beta: the December 2026 shakedown run on real prices. Results reset on January 4, 2027."
            if phase == "beta" else "")
    with open(os.path.join(DOCS, "journal.html"), "w") as fh:
        fh.write(theme.page("Maple Momentum: journal entries", body, "index.html", "Fund website", beta_note=note))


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

    data = {"phase": phase, "live": phase == "live", "beta_start": config.BETA_START, "multi": config.multi(),
            "alt_label": "60/40 Canadian balanced" if config.multi() else "Equal-weight TSX 60",
            "sleeve_targets": [{"key": k, "name": config.SLEEVE_NAMES[k], "share": w} for k, w in config.SLEEVES.items()],
            "live_start": config.LIVE_START, "letters": []}
    if path:
        ledger = Ledger(path)
        nav = load_series(ledger.db)
        dashboard.build(ledger, out=os.path.join(DOCS, "dashboard.html"), phase=phase)
        alt = "SIXTY_FORTY" if config.multi() else "EW_TSX60"
        series = [{"date": d.strftime("%Y-%m-%d"), "nav": round(float(r.nav), 2),
                   "xiu": round(float(r.benchmark), 4),
                   "ew": None if alt not in nav or np.isnan(getattr(r, alt)) else round(float(getattr(r, alt)), 4)}
                  for d, r in nav.iterrows()]
        nf = net_of_fees(nav["nav"])
        data.update({
            "asof": nav.index[-1].strftime("%Y-%m-%d"),
            "inception": nav.index[0].strftime("%B %d, %Y").replace(" 0", " "),
            "nav": float(nav["aum"].iloc[-1]),            # money in the fund; returns use the performance NAV
            "fund_return": float(nav["nav"].iloc[-1] / config.START_CAPITAL - 1),
            "net_fees_return": float(nf.iloc[-1] / config.START_CAPITAL - 1),
            "xiu_return": float(nav["benchmark"].iloc[-1] / nav["benchmark"].iloc[0] - 1),
            "max_drawdown": float((nav["nav"] / nav["nav"].cummax() - 1).min()),
            "exposure": exposures(ledger.db, nav.index[-1].strftime("%Y-%m-%d")),
            "series": series, "latest_trade": _ticket(ledger), "sleeves": sleeve_stats(ledger.db),
            "aum": float(nav["aum"].iloc[-1]),
            "risk": _risk(ledger, nav),
            "event_pnl": float(pd.read_sql("SELECT COALESCE(SUM(pnl),0) AS s FROM pnl_daily WHERE book='Event'",
                                           ledger.db)["s"].iloc[0])})
        ledger.db.close()
        _journal_page(path, phase)
        if phase == "live":
            data["letters"] = _letters(nav) + _letters(None, beta_letters_dir, "letters/beta", "Beta: ")
        else:
            data["letters"] = _letters(nav, beta_letters_dir, "letters/beta", "Beta: ")
    else:
        with open(os.path.join(DOCS, "dashboard.html"), "w") as fh:
            fh.write(theme.page("Maple Momentum: dashboard", (
                "<h1>The beta begins at the market open on December 1, 2026</h1><p class=sub>Long and short "
                "positions, exposure, every trade with its reason, and performance appear here once the first "
                "trades are made. The official track record starts on January 4, 2027.</p>"), "index.html", "Fund website"))
    if not path:
        _journal_page(None, phase)
    with open(os.path.join(DOCS, "site.json"), "w") as fh:
        json.dump(data, fh)
    import hqbuild
    hqbuild.build()
    return os.path.join(DOCS, "index.html")
