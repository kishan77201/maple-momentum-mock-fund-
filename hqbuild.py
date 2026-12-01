"""Builds docs/hq.json (data for the HQ page), the HQ page itself, and the files
that let a phone install the site as an app (manifest + icons).

Everything comes from the code and research files, so the HQ never drifts from
the fund: rules from config.py, the comparison from research/rule_comparison.md.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil

import config

DOCS = "docs"

LIBRARY = [
    ("Fund website", "Public site", "Every weekday", "index.html"),
    ("Fund dashboard", "Positions, exposure, trades", "Every weekday", "dashboard.html"),
    ("Monthly letters", "Fund letters", "First week of each month", "index.html#latest"),
    ("Journal entries", "Double-entry journal and trial balance", "Every weekday", "journal.html"),
    ("Financial statements (Excel)", "Balance sheet, income statement, changes in net assets, cash flows",
     "First trading day of each month", "https://github.com/kishan77201/maple-momentum-mock-fund-/tree/main/letters/statements"),
    ("Merger arbitrage deal list", "Announced deals the fund can trade", "Updated as deals are announced, close or break",
     "https://github.com/kishan77201/maple-momentum-mock-fund-/blob/main/deals.csv"),
    ("Code and data", "GitHub repository", "Every change", "https://github.com/kishan77201/maple-momentum-mock-fund-"),
    ("Rule comparison on real prices", "Research", "Reruns when the rules change",
     "https://github.com/kishan77201/maple-momentum-mock-fund-/blob/main/research/rule_comparison.md"),
    ("Weekly research notes", "Market briefing and emerging themes", "Saturdays", ""),
]

AUTOMATIONS = [
    ("Morning trading run", "Weekdays, about 9:50 am Toronto", "Trades at the market open, explains each trade, rebuilds this site"),
    ("Evening close run", "Weekdays, 5:30 pm Toronto", "Runs the tests, marks the fund at the close, writes letters, rebuilds this site"),
    ("Rule comparison", "Whenever the rules change", "Backtests every version of the rules on real prices"),
    ("Weekly research note", "Saturdays, 7:32 am Toronto", "Fund review, market news, opportunities and threats, emerging themes, week ahead"),
    ("Financial statements", "First trading day of each month, evening run", "Builds last month's balance sheet, income statement, changes in net assets, cash flow statement, trial balance and journal entries in Excel, with checks that tie them to the ledger"),
    ("Borrow fees", "Weekdays, with the evening run", "Saves each stock's borrow fee and shares available to short from Interactive Brokers' public list"),
    ("Broker sync", "Weekdays: evening and morning", "Evening: reconciles with the Interactive Brokers paper account and sends tomorrow's on-open orders. Morning: reads the fills"),
]

MILESTONES = [  # (date, label)
    ("2026-11-29", "Website and code go live on GitHub"),
    ("2026-11-29", "Real-price test; long trailing stop dropped"),
    ("2026-11-30", "Switch to the long/short design"),
    ("2026-11-30", "Switch to a multi-strategy fund: macro, quant, long/short equity, merger arbitrage"),
    (config.BETA_START, "Multi-strategy beta makes its first trades at the market open"),
    ("2026-12-05", "First weekly research note"),
    ("2026-12-01", "Per-stock trading costs and the Interactive Brokers link built; broker starts in shadow mode once the account is connected"),
    (config.LIVE_START, "Official track record starts, with per-stock costs and real broker fills; December beta letter published"),
    ("2027-02-01", "First official monthly letter (January)"),
]


def _pct(x: float) -> str:
    return f"{x:.0%}"


def multi_rules() -> list[tuple]:
    s = config.SLEEVES
    return [
        ("Capital split", ", ".join(f"{config.SLEEVE_NAMES[k].lower()} {_pct(w)}" for k, w in s.items())
         + "; reset to these shares each quarter", "Quarterly"),
        ("Global macro", "13 ETFs across stocks, bonds, gold, commodities and currencies, weighted by risk and tilted "
                         f"by growth, inflation, yield-curve and US-dollar signals; aims for {_pct(config.MACRO_TARGET_VOL)} "
                         "volatility", config.MACRO_REBALANCE.capitalize()),
        ("Quantitative trading", "Trend following on the same ETFs: long rising trends and short falling ones, "
                                 f"measured over 1, 3, 6 and 12 months; aims for {_pct(config.QUANT_TARGET_VOL)} volatility",
         config.QUANT_REBALANCE.capitalize()),
        ("Leverage for macro and quant", f"Positions up to {config.SLEEVE_MAX_GROSS:g}x each strategy's capital; "
                                         f"no ETF above {_pct(config.ETF_MAX_WEIGHT)}; scaled back daily above "
                                         f"{config.SLEEVE_MAX_GROSS * 1.1:.1f}x", "Daily"),
        ("Long/short equity", f"Top {config.N_HOLDINGS} TSX 60 stocks by risk-adjusted momentum long, {config.N_SHORTS} "
                              f"weakest short; net at or below {_pct(config.NET_MAX)} with an XIU hedge; "
                              f"{_pct(config.SECTOR_CAP)} sector caps", "Monthly"),
        ("Squeeze stop", f"Cover a short {_pct(config.SHORT_STOP)} above its low since shorting", "Daily"),
        ("Merger arbitrage", f"Announced deals with a {config.DEAL_MIN_SPREAD:.1%} to {_pct(config.DEAL_MAX_SPREAD)} "
                             f"spread, up to {_pct(config.DEAL_MAX_WEIGHT)} each; the rest in a merger-arbitrage ETF", "Weekly"),
        ("Deal exits", f"When a deal completes or breaks, under {config.DEAL_TAKE:.1%} of spread is left, or the target "
                       f"falls {_pct(config.DEAL_BREAK_STOP)} below entry", "Daily"),
        ("Costs and cash", f"Until {config.COST_MODEL_START}: {config.ETF_COST_BPS:g} bp per ETF trade, {config.COST_BPS:g} bp "
                           f"per stock trade, {_pct(config.BORROW_COST)} a year borrow on shorts. From {config.COST_MODEL_START}: "
                           "each order pays half its own bid-ask spread, market impact by its share of daily volume, and "
                           "Interactive Brokers commissions; each short pays its own borrow fee. Cash earns the Bank of "
                           "Canada rate", "Every trade"),
        ("Order limits", f"From {config.COST_MODEL_START}: at most {config.MAX_ADV_SHARE:.0%} of a stock's daily volume per "
                         "order; shorts only up to the shares available to borrow", "Every trade"),
        ("Broker", "Orders mirrored to an Interactive Brokers paper account as market-on-open orders and reconciled "
                   f"every evening; from {config.BROKER_LIVE_START} the books use its real fill prices"
                   if config.BROKER_MODE == "live" else "Orders mirrored to an Interactive Brokers paper account "
                   "and reconciled every evening", "Daily"),
        ("Rule changes", "Only between months, backtested and logged", "Governance"),
    ]


def rules() -> list[dict]:
    if config.multi():
        return [{"rule": a, "setting": b, "when": c} for a, b, c in multi_rules()]
    r = [
        ("Score", "12-1 month momentum ÷ 1-year volatility", "Monthly"),
        ("Long book", f"Top {config.N_HOLDINGS} above their {config.TREND_MA}-day average, about "
                      f"{config.target_weight():.1%} each; hold until past #{config.BUFFER_RANK}", "Monthly"),
    ]
    if config.long_short():
        r += [
            ("Short book", f"{config.N_SHORTS} weakest below their {config.TREND_MA}-day average, "
                           f"{config.short_weight():.0%} each; cover past #{config.SHORT_BUFFER_RANK}", "Monthly"),
            ("Net exposure", f"At or below {_pct(config.NET_MAX)}" +
             (", using an XIU hedge" if config.USE_INDEX_HEDGE else ""), "Monthly"),
        ]
    r += [("Sector caps", f"{_pct(config.SECTOR_CAP)} per sector" + (", each side" if config.long_short() else ""), "Monthly")]
    if config.USE_VOL_TARGET:
        r.append(("Volatility target", f"Scale the book down above {_pct(config.TARGET_VOL)} a year", "Monthly"))
    if config.long_short():
        r.append(("Squeeze stop", f"Cover a short {_pct(config.SHORT_STOP)} above its low since shorting", "Daily"))
        r.append(("Size limits", f"Shorts above {_pct(config.SHORT_TRIM)} or longs above {_pct(config.TRIM_TRIGGER)} are cut back", "Daily"))
    else:
        r.append(("Size limit", f"Longs above {_pct(config.TRIM_TRIGGER)} are cut back", "Daily"))
    if config.USE_TRAILING_STOP:
        r.append(("Trailing stop", f"Sell a long {_pct(config.TRAILING_STOP)} below its peak", "Daily"))
    r.append(("Costs", f"{config.COST_BPS:g} bps per trade" +
              (f"; {_pct(config.BORROW_COST)} a year borrow on shorts" if config.long_short() else ""), "Every trade"))
    r.append(("Rule changes", "Only between months, backtested and logged", "Governance"))
    return [{"rule": a, "setting": b, "when": c} for a, b, c in r]


def comparison(path: str = os.path.join("research", "rule_comparison.md")) -> list[dict]:
    """Parse the Markdown table that the research job writes."""
    if not os.path.exists(path):
        return []
    lines = [l.strip() for l in open(path) if l.strip().startswith("|")]
    if len(lines) < 3:
        return []
    cells = lambda l: [c.strip() for c in l.strip("|").split("|")]
    head = cells(lines[0])
    rows = []
    for l in lines[2:]:
        c = cells(l)
        if len(c) != len(head):
            continue
        row = dict(zip(head, c))

        def num(k):
            v = row.get(k, "").replace("%", "").replace("C$", "").replace(",", "")
            try:
                return float(v) / (100 if "%" in row.get(k, "") else 1)
            except ValueError:
                return None
        rows.append({"variant": row.get("Variant", ""), "ann_return": num("Ann. return"), "sharpe": num("Sharpe"),
                     "max_drawdown": num("Max drawdown"), "beta": num("Beta to XIU"), "avg_net": num("Avg net"),
                     "current": row.get("Variant", "").lower().startswith(("live rules", "multi-strategy"))})
    return rows


def sleeve_backtest(path: str = os.path.join("research", "rule_comparison.md")) -> list[dict]:
    """The research job's strategy-by-strategy table."""
    if not os.path.exists(path):
        return []
    text = open(path).read()
    if "## Strategy by strategy" not in text:
        return []
    first = text.split("## Strategy by strategy", 1)[1].split("\n## ", 1)[0]
    lines = [l.strip() for l in first.splitlines() if l.strip().startswith("|")]
    out = []
    for l in lines[2:]:
        c = [x.strip() for x in l.strip("|").split("|")]
        if len(c) != 7:
            continue
        p = lambda v: float(v.replace("%", "")) / 100
        out.append({"name": c[0], "share": p(c[1]), "ann_return": p(c[2]), "vol": p(c[3]), "sharpe": float(c[4]),
                    "max_drawdown": p(c[5]), "corr_xiu": float(c[6])})
    return out


def _desk():
    try:
        import desk
        return desk.summary()
    except Exception:  # noqa: BLE001
        return None


def _execution():
    try:
        import broker
        st = broker.status()
    except Exception:  # noqa: BLE001
        st = {}
    return {**st, "connected": bool(st.get("latest") or st.get("next_orders")),
            "cost_model": config.COST_MODEL, "cost_start": config.COST_MODEL_START,
            "max_adv": config.MAX_ADV_SHARE}


def _curve(path: str = os.path.join("research", "backtest_curve.json")):
    if not os.path.exists(path):
        return None
    c = json.load(open(path))
    return None if c.get("demo") else c


def build(today: dt.date | None = None) -> None:
    today = today or dt.date.today()
    os.makedirs(DOCS, exist_ok=True)
    here = os.path.dirname(os.path.abspath(__file__))
    shutil.copy(os.path.join(here, "site", "hq.html"), os.path.join(DOCS, "hq.html"))

    upcoming = [d for d, _ in MILESTONES if dt.date.fromisoformat(d) > today]
    nxt = min(upcoming) if upcoming else None
    milestones = [{"date": d, "label": lab,
                   "status": "Done" if dt.date.fromisoformat(d) <= today else ("Next" if d == nxt else "Planned")}
                  for d, lab in sorted(MILESTONES)]
    data = {
        "fund": {"name": config.FUND_NAME, "strategy": config.STRATEGY, "capital": config.START_CAPITAL,
                 "beta_start": config.BETA_START, "live_start": config.LIVE_START,
                 "long_target": config.INVESTED_FRACTION,
                 "short_target": config.SHORT_BOOK if config.long_short() else 0.0,
                 "net_max": config.NET_MAX if config.long_short() else None,
                 "vol_target": config.TARGET_VOL if config.USE_VOL_TARGET else None,
                 "sleeves": [{"key": k, "name": config.SLEEVE_NAMES[k], "share": w} for k, w in config.SLEEVES.items()]
                 if config.multi() else []},
        "sleeve_backtest": sleeve_backtest(),
        "desk": _desk(),
        "execution": _execution(),
        "rules": rules(),
        "comparison": comparison(),
        "milestones": milestones,
        "library": [{"name": a, "kind": b, "cadence": c, "link": d} for a, b, c, d in LIBRARY],
        "automations": [{"name": a, "schedule": b, "does": c} for a, b, c in AUTOMATIONS],
        "backtest_curve": _curve(),
        "built": today.isoformat(),
    }
    with open(os.path.join(DOCS, "hq.json"), "w") as fh:
        json.dump(data, fh, ensure_ascii=False)

    # installable on a phone: web app manifest + icons
    with open(os.path.join(DOCS, "manifest.webmanifest"), "w") as fh:
        json.dump({"name": "Maple Momentum HQ", "short_name": "Maple HQ", "start_url": "hq.html", "scope": "./",
                   "display": "standalone", "background_color": "#0E2620", "theme_color": "#0E2620",
                   "icons": [{"src": "icon-192.png", "sizes": "192x192", "type": "image/png"},
                             {"src": "icon-512.png", "sizes": "512x512", "type": "image/png"}]}, fh)
    for size in (180, 192, 512):
        _icon(os.path.join(DOCS, f"icon-{size}.png"), size)


def _icon(path: str, size: int) -> None:
    """Night-green square with the gold-ruled 'M' seal, drawn with Pillow if available."""
    if os.path.exists(path):
        return
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        return
    img = Image.new("RGB", (size, size), "#0E2620")
    d = ImageDraw.Draw(img)
    m = round(size * 0.2)
    d.rectangle([m, m, size - m, size - m], outline="#B08D3C", width=max(2, size // 64))
    font = None
    for f in ("/usr/share/fonts/truetype/google-fonts/Lora-Variable.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"):
        if os.path.exists(f):
            font = ImageFont.truetype(f, round(size * 0.42))
            break
    d.text((size / 2, size / 2 + size * 0.02), "M", fill="#FFFFFF", font=font or ImageFont.load_default(), anchor="mm")
    img.save(path)

if __name__ == "__main__":
    build()
    print("Built docs/hq.html and docs/hq.json")
