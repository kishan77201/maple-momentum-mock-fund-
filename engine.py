"""One trading day of the fund: risk checks or monthly rebalance, fills, NAV.

Timing rule (no look-ahead): every DECISION uses closes up to the previous
trading day; every FILL happens at today's close.
"""
from __future__ import annotations

import json
import math

import pandas as pd

import config
from ledger import Ledger
from strategy import exposure_scale, score_universe, select
from universe import members_on, sector_of

RULE_TEXT = {
    "new_position": "Monthly rebalance: stock entered the top-15 eligible list",
    "exit": "Monthly rebalance: stock no longer qualifies for the portfolio",
    "resize": "Monthly rebalance: position more than 1 pp away from target weight",
    "trailing_stop": "Daily risk check: close fell 15% or more below peak since purchase",
    "trim": "Daily risk check: position drifted above the 12% trim trigger",
}


def run_day(ledger: Ledger, prices: pd.DataFrame, date: pd.Timestamp, explain) -> dict:
    idx = prices.index.get_loc(date)
    if idx < config.MIN_HISTORY:
        raise ValueError(f"Not enough history before {date.date()} (need {config.MIN_HISTORY} days).")
    d = date.strftime("%Y-%m-%d")
    hist = prices.iloc[:idx]                 # closes up to YESTERDAY
    yday = hist.ffill().iloc[-1]
    today = prices.iloc[idx].fillna(yday)    # fill prices (a missing quote reuses the last close)
    prev_date = prices.index[idx - 1]
    members = members_on(date)               # point-in-time index membership

    inception = ledger.get("inception") is None
    if inception:
        ledger.set("inception", d)
        ledger.cash = config.START_CAPITAL

    # 1) overnight P&L on positions carried into today, then peaks from yesterday's close
    for t, p in ledger.positions().items():
        y, px = yday[t], today[t]
        ledger.add_pnl(d, t, p["shares"] * (px - y))
        ledger.update_peak(t, y)
    pos = ledger.positions()

    nav_now = ledger.cash + sum(p["shares"] * today[t] for t, p in pos.items())
    rebalance = inception or date.month != prev_date.month

    if rebalance:
        orders, scores, scale = _plan_rebalance(pos, hist, today, nav_now, members)
        ledger.set("exposure_scale", scale)
    else:
        scale = float(ledger.get("exposure_scale", 1.0))
        orders, scores = _plan_risk(pos, hist, today, nav_now, ledger.cash, scale), None

    trade_ids = _execute(ledger, orders, today, nav_now, d)

    # 2) end-of-day NAV + holdings snapshot
    pos = ledger.positions()
    invested = sum(p["shares"] * today[t] for t, p in pos.items())
    nav = ledger.cash + invested
    ledger.add_nav(d, nav, ledger.cash, invested, float(today[config.BENCHMARK]))
    sector_w: dict[str, float] = {}
    for t, p in pos.items():
        v = p["shares"] * today[t]
        sector_w[sector_of(t)] = sector_w.get(sector_of(t), 0) + v / nav
        ledger.add_holding(d, t, p["shares"], float(today[t]), v, v / nav, sector_of(t))
    _record_benchmarks(ledger, d, today, yday, members, inception)

    # 3) finish each trade's fact record with post-trade weights, then explain it
    for tid, o in trade_ids:
        sh_after = pos[o["ticker"]]["shares"] if o["ticker"] in pos else 0
        o["facts"]["weight_after"] = round(sh_after * today[o["ticker"]] / nav, 4)
        o["facts"]["sector_weight_after"] = round(sector_w.get(o["facts"]["sector"], 0.0), 4)
        o["facts"]["fund_nav_after"] = round(nav, 2)
        ledger.db.execute("UPDATE trades SET facts=? WHERE id=?",
                          (json.dumps(o["facts"], default=float), tid))
        ledger.set_rationale(tid, explain(o["facts"]))

    ledger.commit()
    return {"date": d, "nav": nav, "trades": len(trade_ids), "rebalance": rebalance}


# ---------------------------------------------------------------- benchmarks
def _record_benchmarks(ledger, d, today, yday, members, inception):
    """Extra ETF benchmarks, plus an equal-weight index of the current members
    and its sector weights/returns (used for performance attribution)."""
    for b in config.EXTRA_BENCHMARKS:
        if b in today and pd.notna(today[b]):
            ledger.add_bench(d, b, float(today[b]))
    rets = {}
    for t, sec in members.items():
        if t in today and pd.notna(today[t]) and pd.notna(yday.get(t)) and yday[t] > 0:
            rets.setdefault(sec, []).append(today[t] / yday[t] - 1)
    n = sum(len(v) for v in rets.values())
    ew = float(ledger.get("ew_index", 100.0))
    if not inception and n:
        ew *= 1 + sum(sum(v) for v in rets.values()) / n
    ledger.set("ew_index", ew)
    ledger.add_bench(d, "EW_TSX60", ew)
    for sec, v in rets.items():
        ledger.add_sector_bench(d, sec, len(v) / n, sum(v) / len(v))


# ---------------------------------------------------------------- planning
def _metrics(scores, t):
    if scores is None or t not in scores.index:
        return {}
    r = scores.loc[t]
    elig = r["elig_rank"]
    return {"rank": int(r["rank"]), "n_scored": int(len(scores)),
            "eligible_rank": None if pd.isna(elig) else int(elig),
            "n_eligible": int(scores["uptrend"].sum()),
            "buy_rank_limit": config.N_HOLDINGS, "sell_buffer_rank": config.BUFFER_RANK,
            "score": round(float(r["score"]), 3),
            "momentum_12_1": round(float(r["momentum"]), 4), "volatility": round(float(r["volatility"]), 4),
            "prev_close": round(float(r["last_close"]), 2), "ma200": round(float(r["ma200"]), 2),
            "above_200d_ma": bool(r["uptrend"])}


def _plan_rebalance(pos, hist, today, nav, members):
    scores = score_universe(hist, members)
    selected, reasons = select(scores, held=pos.keys())
    scale, est_vol = exposure_scale(hist, selected)
    tw = config.target_weight() * scale
    orders = []
    for t, p in pos.items():
        if t not in selected:
            orders.append(_order(t, "SELL", p["shares"], "exit", {
                **_metrics(scores, t),
                "reason": reasons.get(t, "it is no longer in the universe or lacks enough price history"),
                "weight_before": round(p["shares"] * today[t] / nav, 4)}))
    for t in selected:
        price = today[t]
        target_sh = math.floor(tw * nav / price)
        cur = pos[t]["shares"] if t in pos else 0
        cur_w = cur * price / nav
        base = {**_metrics(scores, t), "target_weight": round(tw, 4), "weight_before": round(cur_w, 4)}
        if config.USE_VOL_TARGET:
            base.update({"vol_target": config.TARGET_VOL, "portfolio_vol_estimate": round(est_vol, 4),
                         "exposure_scale": round(scale, 3)})
        if cur == 0:
            orders.append(_order(t, "BUY", target_sh, "new_position", base))
        elif abs(cur_w - tw) > config.TRADE_THRESHOLD and target_sh != cur:
            side = "BUY" if target_sh > cur else "SELL"
            orders.append(_order(t, side, abs(target_sh - cur), "resize", base))
    return orders, scores, scale


def _plan_risk(pos, hist, today, nav_now, cash, scale=1.0):
    """Daily checks, decided on YESTERDAY's closes, filled at today's close."""
    tw = config.target_weight() * scale
    y_nav = cash + sum(p["shares"] * hist[t].ffill().iloc[-1] for t, p in pos.items())
    orders = []
    for t, p in pos.items():
        y = float(hist[t].ffill().iloc[-1])
        peak = float(p["peak_close"])
        drop = 1 - y / peak
        if config.USE_TRAILING_STOP and drop >= config.TRAILING_STOP:
            orders.append(_order(t, "SELL", p["shares"], "trailing_stop", {
                "peak_close_since_purchase": round(peak, 2), "prev_close": round(y, 2),
                "drop_from_peak": round(drop, 4), "stop_level": config.TRAILING_STOP,
                "weight_before": round(p["shares"] * today[t] / nav_now, 4)}))
            continue
        y_w = p["shares"] * y / y_nav
        if y_w > config.TRIM_TRIGGER:
            keep = math.floor(tw * nav_now / today[t])
            orders.append(_order(t, "SELL", p["shares"] - keep, "trim", {
                "weight_before": round(y_w, 4), "trim_trigger": config.TRIM_TRIGGER,
                "target_weight": round(tw, 4)}))
    return orders


def _order(t, side, shares, rule, facts):
    return {"ticker": t, "side": side, "shares": int(shares), "rule": rule,
            "facts": {"ticker": t, "sector": sector_of(t), "side": side, "rule": rule,
                      "rule_description": RULE_TEXT[rule], **facts}}


# ---------------------------------------------------------------- execution
def _execute(ledger: Ledger, orders, today, nav, d):
    cost_rate = config.COST_BPS / 10_000
    done = []
    sells = [o for o in orders if o["side"] == "SELL" and o["shares"] > 0]
    buys = sorted((o for o in orders if o["side"] == "BUY" and o["shares"] > 0),
                  key=lambda o: o["facts"].get("rank", 999))
    for o in sells:
        t = o["ticker"]
        px = float(today[t])
        p = ledger.positions()[t]
        sh = min(o["shares"], p["shares"])
        value = sh * px
        cost = value * cost_rate
        ledger.cash = ledger.cash + value - cost
        ledger.upsert_position(t, p["shares"] - sh, p["avg_cost"], p["entry_date"], p["peak_close"])
        if p["avg_cost"]:
            o["facts"]["realized_return_on_sold_shares"] = round(px / p["avg_cost"] - 1, 4)
        done.append(_record(ledger, o, sh, px, value, cost, d))
    for o in buys:
        t = o["ticker"]
        px = float(today[t])
        spendable = ledger.cash - config.MIN_CASH * nav
        affordable = math.floor(max(spendable, 0) / (px * (1 + cost_rate)))
        sh = min(o["shares"], affordable)
        if sh <= 0:
            continue
        value = sh * px
        cost = value * cost_rate
        ledger.cash = ledger.cash - value - cost
        p = ledger.positions().get(t)
        if p:
            new_sh = p["shares"] + sh
            avg = (p["shares"] * p["avg_cost"] + value) / new_sh
            ledger.upsert_position(t, new_sh, avg, p["entry_date"], max(p["peak_close"], px))
        else:
            ledger.upsert_position(t, sh, px, d, px)
        if sh < o["shares"]:
            o["facts"]["note"] = f"order cut from {o['shares']} to {sh} shares by the 2% minimum-cash rule"
        done.append(_record(ledger, o, sh, px, value, cost, d))
    return done


def _record(ledger, o, sh, px, value, cost, d):
    o["shares"] = sh
    o["facts"].update({"date": d, "shares": sh, "fill_price": round(px, 2),
                       "trade_value": round(value, 2), "trading_cost": round(cost, 2)})
    tid = ledger.add_trade({"date": d, "ticker": o["ticker"], "side": o["side"], "shares": sh,
                            "price": px, "value": value, "cost": cost, "rule": o["rule"],
                            "facts": o["facts"]})
    return tid, o
