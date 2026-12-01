"""Real-crisis replays, stress tests and value at risk, on the fund's CURRENT positions.

Each episode is a real market event. Its "shock" window is how prices moved while
it hit; its "after" window is what happened next. Applying each ticker's ACTUAL
return over those windows to today's positions answers "what would this do to us
now?" (a stress test), and lets the event desk replay a real crisis with a real
outcome. Tickers with no price history for an episode use a stand-in: Canadian
stocks use XIU, deal targets use the merger-arbitrage ETF.
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import config

EPISODES = [
    dict(key="covid", name="COVID-19 crash, February-March 2020",
         headline="A fast-spreading virus shuts down economies; stocks fall more than 30% in a month",
         background="Governments order lockdowns, oil collapses and credit markets seize up before central banks step in.",
         shock=("2020-02-20", "2020-03-23"), after=("2020-03-23", "2020-04-30"),
         hedge=("TLT", 0.20, 0.0, "Buy long-term Treasuries (20% of NAV) as a flight-to-safety hedge")),
    dict(key="vaccine", name="Vaccine rotation, November 2020",
         headline="A vaccine breakthrough sparks a violent rotation from last year's winners into beaten-down stocks",
         background="Momentum strategies suffer as the weakest stocks rally hardest.",
         shock=("2020-11-06", "2020-11-13"), after=("2020-11-13", "2020-12-31"),
         hedge=("SHORTS", 0.5, 0.0, "Cover half of the equity short book now")),
    dict(key="ukraine", name="Russia's invasion of Ukraine, February-March 2022",
         headline="A full-scale invasion in Eastern Europe sends oil, gas and grain prices soaring",
         background="Sanctions hit commodity supply; energy spikes while global stocks slide.",
         shock=("2022-02-23", "2022-03-08"), after=("2022-03-08", "2022-04-08"),
         hedge=("DBC", 0.10, 0.0, "Buy broad commodities (10% of NAV)")),
    dict(key="rates2022", name="The 2022 inflation and rate shock",
         headline="Inflation hits a 40-year high and central banks raise rates at the fastest pace in decades",
         background="Stocks and bonds fall together, the worst year for a 60/40 portfolio in a generation.",
         shock=("2021-12-31", "2022-06-16"), after=("2022-06-16", "2022-08-16"),
         hedge=("TLT", -0.20, 0.0, "Short long-term Treasuries (20% of NAV)")),
    dict(key="svb", name="Silicon Valley Bank failure, March 2023",
         headline="A large US bank fails after a deposit run, and bank stocks tumble worldwide",
         background="Regulators guarantee deposits as investors flee to government bonds.",
         shock=("2023-03-08", "2023-03-17"), after=("2023-03-17", "2023-04-14"),
         hedge=("TLT", 0.20, 0.0, "Buy long-term Treasuries (20% of NAV)")),
    dict(key="bonds2023", name="The 2023 bond rout",
         headline="Long-term yields surge to 16-year highs as markets price 'higher for longer'",
         background="Long bonds fall more than 15% in three months and stocks slip.",
         shock=("2023-07-31", "2023-10-19"), after=("2023-10-19", "2023-12-29"),
         hedge=("TLT", -0.20, 0.0, "Short long-term Treasuries (20% of NAV)")),
    dict(key="yen", name="Yen carry-trade unwind, August 2024",
         headline="The yen surges and a crowded carry trade unwinds; Japan's market falls 12% in a day",
         background="Leveraged positions funded in yen are dumped worldwide and volatility spikes.",
         shock=("2024-07-31", "2024-08-05"), after=("2024-08-05", "2024-08-30"),
         hedge=("FXY", 0.15, 0.0, "Buy the yen (15% of NAV)")),
    dict(key="tariffs", name="US 'Liberation Day' tariffs, April 2025",
         headline="Sweeping US tariffs on every trading partner trigger a global sell-off",
         background="Stocks suffer one of their sharpest two-day drops on record before a tariff pause.",
         shock=("2025-04-02", "2025-04-08"), after=("2025-04-08", "2025-05-09"),
         hedge=("SPY", -0.20, 0.008, "Buy S&P 500 put options covering 20% of NAV")),
]


def window_returns(px: pd.DataFrame, start: str, end: str) -> pd.Series:
    a = px.loc[:pd.Timestamp(start)].ffill().iloc[-1]
    b = px.loc[:pd.Timestamp(end)].ffill().iloc[-1]
    return b / a - 1


def _ret(h: dict, r: pd.Series) -> float:
    t = h["ticker"]
    v = r.get(t, np.nan)
    if pd.notna(v):
        return float(v)
    if h["sleeve"] == "merger_arb":
        return float(r.get(config.ARB_ETF, 0.0)) * 2       # deal targets swing about twice the arb ETF
    return float(r.get(config.BENCHMARK, 0.0))


def pnl_by_sleeve(holdings: list[dict], r: pd.Series) -> dict[str, float]:
    out: dict[str, float] = {}
    for h in holdings:
        out[h["sleeve"]] = out.get(h["sleeve"], 0.0) + float(h["value"]) * _ret(h, r)
    return out


def stress_tests(holdings: list[dict], nav: float, px: pd.DataFrame) -> list[dict]:
    out = []
    for e in EPISODES:
        try:
            r = window_returns(px, *e["shock"])
        except (IndexError, KeyError):
            continue
        p = pnl_by_sleeve(holdings, r)
        tot = sum(p.values())
        out.append({"episode": e["name"], "pnl": round(tot, 2), "pct": round(tot / nav, 4) if nav else 0.0,
                    "by_sleeve": {k: round(v, 2) for k, v in p.items()}, "xiu": round(float(r.get(config.BENCHMARK, np.nan)), 4)})
    return out


def value_at_risk(holdings: list[dict], nav: float, px: pd.DataFrame, days: int = 250) -> dict:
    """1-day historical VaR and expected shortfall at 95%, from the last year of daily moves."""
    rets = px.ffill().pct_change().iloc[-days:]
    pnl = pd.Series(0.0, index=rets.index)
    for h in holdings:
        t = h["ticker"]
        if t in rets and rets[t].notna().sum() > days * 0.8:
            r = rets[t].fillna(0.0)
        elif h["sleeve"] == "merger_arb":
            r = rets[config.ARB_ETF].fillna(0.0) * 2
        else:
            r = rets[config.BENCHMARK].fillna(0.0)
        pnl = pnl + float(h["value"]) * r
    q = float(np.percentile(pnl, 5))
    es = float(pnl[pnl <= q].mean())
    return {"var95": round(-q, 2), "es95": round(-es, 2), "var95_pct": round(-q / nav, 4) if nav else 0.0,
            "es95_pct": round(-es / nav, 4) if nav else 0.0, "days": int(len(pnl))}
