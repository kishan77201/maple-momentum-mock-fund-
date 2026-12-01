"""Merger arbitrage sleeve.

Buys the shares of companies that have agreed to be acquired, and earns the gap
(the "spread") between the market price and the offer when the deal closes.
For deals paid in the buyer's stock, it also shorts the buyer's shares in the
offer ratio, so only the deal spread is left.

The deal list lives in deals.csv and is maintained by hand from announcements
(see the weekly research note). Rules:
  * enter a pending deal if the gross spread is between 0.5% and 25%
    (a wider spread means the market doubts the deal will close);
  * equal weight across deals, at most 20% of the sleeve in any one deal;
  * exit when the deal closes or is terminated, when less than 0.3% of spread is
    left, or if the target closes 15% below the entry price (a likely break);
  * capital not committed to deals is held in the IQ Merger Arbitrage ETF (MNA),
    which is also what the sleeve holds in backtests before the deal list starts.
"""
from __future__ import annotations

import csv
import os
from functools import lru_cache

import numpy as np
import pandas as pd

import config

DEALS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "deals.csv")


@lru_cache(maxsize=1)
def deals() -> tuple[dict, ...]:
    if not os.path.exists(DEALS_FILE):
        return ()
    out = []
    with open(DEALS_FILE) as fh:
        for r in csv.DictReader(l for l in fh if not l.startswith("#")):
            r = {k: (v or "").strip() for k, v in r.items()}
            r["cash"] = float(r.get("cash_per_share") or 0)
            r["ratio"] = float(r.get("stock_ratio") or 0)
            out.append(r)
    return tuple(out)


def tickers() -> list[str]:
    t = {config.ARB_ETF}
    for d in deals():
        t.add(d["target"])
        if d["ratio"] and d["acquirer"]:
            t.add(d["acquirer"])
    return sorted(t)


def _live(d: dict, date: pd.Timestamp) -> bool:
    if not d["announced"] or pd.Timestamp(d["announced"]) >= date:
        return False
    if d["status"] in ("closed", "terminated") and d.get("status_date") and pd.Timestamp(d["status_date"]) <= date:
        return False
    return True


def _offer(d: dict, px) -> float:
    acq = float(px.get(d["acquirer"], np.nan)) if d["ratio"] else 0.0
    return d["cash"] + d["ratio"] * acq


def _deal_of(ticker: str) -> dict | None:
    for d in deals():
        if d["target"] == ticker:
            return d
    return None


class MergerArb:
    key = "merger_arb"
    fx_hedged = True
    min_cash = True

    @staticmethod
    def sector(t):
        return "Merger arbitrage ETF" if t == config.ARB_ETF else ("Deal target" if _deal_of(t) else "Deal hedge")

    @staticmethod
    def rebalance_due(date, prev_date, inception):
        return inception or date.isocalendar()[1] != prev_date.isocalendar()[1] or (date - prev_date).days > 6

    @staticmethod
    def plan_rebalance(ledger, pos, hist, fill, nav, date):
        from engine import _order
        yday = hist.ffill().iloc[-1]
        live = []
        for d in deals():
            t = d["target"]
            if not _live(d, date) or t not in yday or not np.isfinite(yday[t]) or yday[t] <= 0:
                continue
            if d["ratio"] and not np.isfinite(float(yday.get(d["acquirer"], np.nan))):
                continue
            spread = _offer(d, yday) / yday[t] - 1
            held = t in pos
            if held or config.DEAL_MIN_SPREAD <= spread <= config.DEAL_MAX_SPREAD:
                live.append((d, spread))
        w = min(config.DEAL_MAX_WEIGHT, (0.98 / len(live)) if live else 0.0)
        orders, target_sh = [], {}
        for d, spread in live:
            t = d["target"]
            px = float(fill[t])
            facts = {"deal": f"{d['acquirer_name'] or d['acquirer']} acquiring {d['target_name'] or t}",
                     "deal_type": d["kind"], "cash_per_share": d["cash"], "stock_ratio": d["ratio"],
                     "gross_spread": round(spread, 4), "announced": d["announced"],
                     "expected_close": d["expected_close"], "target_weight": round(w, 4), "source": d["source"]}
            sh = int(w * nav / px)
            target_sh[t] = (sh, facts, "deal_entry" if t not in pos else "deal_resize")
            if d["ratio"] and d["acquirer"]:
                a = d["acquirer"]
                prev = target_sh.get(a, (0, facts, ""))[0]
                target_sh[a] = (prev - int(round(sh * d["ratio"])), {**facts, "leg": "hedge"},
                                "deal_entry" if a not in pos else "deal_resize")
        etf_w = max(0.0, 0.98 - w * len(live))
        etf_px = float(fill.get(config.ARB_ETF, np.nan))
        if np.isfinite(etf_px) and etf_px > 0:
            target_sh[config.ARB_ETF] = (int(etf_w * nav / etf_px), {"target_weight": round(etf_w, 4),
                                         "live_deals": len(live)}, "arb_etf")
        for t, (sh, facts, rule) in target_sh.items():
            cur = pos[t]["shares"] if t in pos else 0
            if sh == cur:
                continue
            band = abs(sh - cur) * float(fill[t]) / nav
            if cur and band < 0.01:                     # leave positions within 1 pp of target
                continue
            orders.append(_order(t, sh - cur, cur, rule, {"weight_before": round(cur * float(fill[t]) / nav, 4),
                                                          **facts}))
        for t, p in pos.items():                        # anything no longer wanted
            if t not in target_sh:
                orders.append(_order(t, -p["shares"], p["shares"], "deal_exit",
                                     {"reason": "the deal is no longer in the book"}))
        return orders, round(w * len(live), 3)

    @staticmethod
    def plan_risk(ledger, pos, hist, fill, nav, date):
        """Daily: exit closed or terminated deals, deals with the spread earned, and likely breaks."""
        from engine import _order
        yday = hist.ffill().iloc[-1]
        orders = []
        for t, p in pos.items():
            d = _deal_of(t)
            if not d or p["shares"] <= 0:
                continue
            reason, rule = None, "deal_exit"
            if not _live(d, date):
                reason = f"the deal was {d['status'] or 'completed'}"
            elif t in hist and pd.isna(hist[t].iloc[-1]):
                reason = "the target's shares stopped trading (the deal has most likely completed)"
            else:
                spread = _offer(d, yday) / yday[t] - 1
                if spread < config.DEAL_TAKE:
                    reason = f"only {spread:.2%} of spread was left to earn"
                elif yday[t] <= p["avg_cost"] * (1 - config.DEAL_BREAK_STOP):
                    reason, rule = (f"the target closed {1 - yday[t] / p['avg_cost']:.1%} below the "
                                    f"${p['avg_cost']:,.2f} entry price"), "deal_break_stop"
            if not reason:
                continue
            facts = {"deal": f"{d['acquirer_name'] or d['acquirer']} acquiring {d['target_name'] or t}",
                     "reason": reason, "entry_price": round(p["avg_cost"], 2), "prev_close": round(float(yday[t]), 2)}
            orders.append(_order(t, -p["shares"], p["shares"], rule, facts))
            a = d["acquirer"]
            if d["ratio"] and a in pos and pos[a]["shares"] < 0:
                orders.append(_order(a, -pos[a]["shares"], pos[a]["shares"], rule, {**facts, "leg": "hedge"}))
        return orders
