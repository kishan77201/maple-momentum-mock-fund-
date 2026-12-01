"""One trading day of the fund: risk checks or monthly rebalance, fills, NAV.

Long/short accounting: positions are signed share counts (shorts are negative).
Selling short adds the proceeds to cash; covering spends cash. NAV is always
cash + sum(shares x price), so a short loses money when its price rises.

Timing rule (no look-ahead): every DECISION uses closes up to the previous
trading day; every FILL happens at today's OPEN (9:30 am Toronto); positions are
then marked at today's close. Without opening prices (synthetic demo data) fills
fall back to today's close.

A day can run in two steps: stage="open" trades at the open (the morning run,
when today's close is not known yet) and stage="close" marks the day at the
close (the evening run). stage="full" does both (backtests and catch-up days).
"""
from __future__ import annotations

import json
import math

import numpy as np
import pandas as pd

import config
import costs
from ledger import Ledger
from strategy import exposure_scale, score_universe, select, select_shorts
from universe import members_on, sector_of

RULE_TEXT = {
    "macro_open": "Weekly macro rebalance: the economic signals call for a new position",
    "macro_resize": "Weekly macro rebalance: position more than the trade band away from its target",
    "macro_close": "Weekly macro rebalance: the economic signals no longer support the position",
    "trend_open": "Monthly trend rebalance: a new trend signal",
    "trend_resize": "Monthly trend rebalance: position more than the trade band away from its target",
    "trend_close": "Monthly trend rebalance: the trend signal faded or reversed",
    "deal_entry": "Merger arbitrage: an announced deal entered the book",
    "deal_resize": "Merger arbitrage: deal position moved back toward its target size",
    "deal_exit": "Merger arbitrage: the deal closed, was terminated, or its spread was earned",
    "deal_break_stop": "Merger arbitrage: target fell far enough below entry to signal the deal may break",
    "short_recall": "Stock loan recalled: the lender asked for the shares back, so the short had to be covered",
    "gross_trim": "Daily risk check: price moves pushed the book above 110% of its gross exposure limit",
    "arb_etf": "Merger arbitrage: capital not committed to individual deals held in a merger-arbitrage ETF",
    "new_long": "Monthly rebalance: stock entered the top-15 eligible longs",
    "exit_long": "Monthly rebalance: stock no longer qualifies as a long",
    "new_short": "Monthly rebalance: stock entered the 14 weakest downtrend stocks",
    "cover_short": "Monthly rebalance: stock no longer qualifies as a short",
    "resize": "Monthly rebalance: position more than 1 pp away from its target weight",
    "hedge": "Monthly rebalance: index hedge sized to keep net exposure within its limit",
    "trailing_stop": "Daily risk check: long fell 15% or more below its peak since purchase",
    "trim": "Daily risk check: long drifted above the 12% trim trigger",
    "short_stop": "Daily risk check: short rose 20% or more above its low since shorting (squeeze stop)",
    "short_trim": "Daily risk check: short grew above the 8% short-size limit",
}
ACTION = {(1, True): "BUY", (-1, True): "SELL", (-1, False): "SHORT", (1, False): "COVER"}


def sector(t: str) -> str:
    return "Index hedge" if t == config.BENCHMARK else sector_of(t)


def book_of(t: str, shares: float) -> str:
    return "Hedge" if t == config.BENCHMARK else ("Long" if shares > 0 else "Short")


class EquityLongShort:
    """The TSX 60 momentum long/short book (the fund's original strategy)."""
    key = "equity_ls"
    min_cash = True                      # long buys must leave a cash buffer; never levered

    @staticmethod
    def sector(t):
        return sector(t)

    @staticmethod
    def rebalance_due(date, prev_date, inception):
        return inception or date.month != prev_date.month

    @staticmethod
    def plan_rebalance(ledger, pos, hist, fill, nav, date):
        return _plan_rebalance(pos, hist, fill, nav, members_on(date))

    @staticmethod
    def plan_risk(ledger, pos, hist, fill, nav, date):
        orders = _plan_risk(pos, hist, fill, nav, ledger.cash, float(ledger.get("exposure_scale", 1.0)))
        return orders + _recalls(pos, hist, date, {o["ticker"] for o in orders})


def _recalls(pos, hist, date, skip) -> list:
    """Stock lenders sometimes recall shares, forcing a cover; far more often after a market drop."""
    import hashlib
    if config.RECALL_DAILY_P <= 0 or len(hist) < 3 or config.BENCHMARK not in hist:
        return []
    x = hist[config.BENCHMARK].dropna()
    stress = len(x) > 2 and x.iloc[-1] / x.iloc[-2] - 1 < -0.03
    p = config.RECALL_STRESS_P if stress else config.RECALL_DAILY_P
    out = []
    for t, q in pos.items():
        if q["shares"] >= 0 or t == config.BENCHMARK or t in skip:
            continue
        u = int(hashlib.sha256(f"{date:%Y-%m-%d}:{t}:recall".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
        if u < p:
            out.append(_order(t, -q["shares"], q["shares"], "short_recall", {
                "reason": "the stock lender recalled the shares" + (" after a sharp market drop" if stress else ""),
                "market_stress": bool(stress)}))
    return out


DEFAULT_STRATEGY = EquityLongShort()


def run_day(ledger: Ledger, prices: pd.DataFrame, date: pd.Timestamp, explain,
            opens: pd.DataFrame | None = None, stage: str = "full", strategy=None) -> dict:
    strategy = strategy or DEFAULT_STRATEGY
    d = date.strftime("%Y-%m-%d")
    hist = prices.loc[prices.index < date]   # closes up to YESTERDAY
    if len(hist) < config.MIN_HISTORY:
        raise ValueError(f"Not enough history before {d} (need {config.MIN_HISTORY} days).")
    yday = hist.ffill().iloc[-1]
    members = members_on(date)               # point-in-time index membership
    res = {"date": d, "trades": 0, "rebalance": False, "nav": None, "stage": stage}

    if ledger.get("opened") != d:
        fill, at = _fill_prices(prices, opens, date, yday)
        res.update(_open(ledger, hist, yday, fill, date, d, explain, at, strategy))
    if stage != "open":
        res["nav"] = _close(ledger, prices.loc[date].fillna(yday), yday, d, members, strategy)
    else:
        res["nav"] = _provisional_nav(ledger, d, strategy)
    ledger.commit()
    return res


def _fill_prices(prices, opens, date, yday):
    """Today's opening prices; a missing open uses yesterday's close. No opens at all: today's close."""
    if has_open(opens, date):
        return opens.loc[date].reindex(prices.columns).fillna(yday).astype(float), "market open"
    if date in prices.index:
        return prices.loc[date].fillna(yday).astype(float), "close"
    raise ValueError(f"No opening prices for {date.date()} yet.")


def _open(ledger, hist, yday, fill, date, d, explain, at="market open", strategy=DEFAULT_STRATEGY) -> dict:
    """Overnight P&L, borrow and cash interest, then the day's decisions (on yesterday's closes) filled at the open."""
    inception = ledger.get("inception") is None
    if inception:
        ledger.set("inception", d)
        ledger.cash = ledger.capital if ledger.capital is not None else config.START_CAPITAL
    elif config.CASH_INTEREST and config.RATE_TICKER in hist.columns and pd.notna(yday.get(config.RATE_TICKER)):
        rate = float(yday[config.RATE_TICKER]) / 100            # Bank of Canada policy rate, in %
        c = ledger.cash
        r = rate if c >= 0 else rate + config.CASH_BORROW_SPREAD
        interest = c * r / 252
        if abs(interest) > 0.005:
            ledger.cash = c + interest
            ledger.add_fee(d, "interest", -interest)             # a negative fee is income
    if (not inception and config.FX_HEDGE and getattr(strategy, "fx_hedged", False)
            and config.US_RATE_TICKER in hist.columns and config.RATE_TICKER in hist.columns):
        gap = (float(yday[config.US_RATE_TICKER]) - float(yday[config.RATE_TICKER])) / 100
        usd = sum(p["shares"] * float(yday[t]) for t, p in ledger.positions().items()
                  if not t.endswith(".TO") and t not in config.CURRENCY_ETFS and pd.notna(yday.get(t)))
        carry = usd * gap / 252                                   # hedging US$ into C$ costs the rate gap
        if np.isfinite(carry) and abs(carry) > 0.005:
            ledger.cash = ledger.cash - carry
            ledger.add_fee(d, "fx_hedge", carry)

    fee = 0.0
    for t, p in ledger.positions().items():
        ledger.add_pnl(d, t, p["shares"] * (fill[t] - yday[t]), book_of(t, p["shares"]))
        ledger.update_peak(t, float(yday[t]))
        if p["shares"] < 0:                               # each short pays its own stock's borrow fee
            fee += -p["shares"] * yday[t] * costs.borrow_rate(t, date) / 252
    if fee > 0.005:
        ledger.cash = ledger.cash - fee
        ledger.add_fee(d, "borrow", fee)
    pos = ledger.positions()

    nav_now = ledger.cash + sum(p["shares"] * fill[t] for t, p in pos.items())
    rebalance = strategy.rebalance_due(date, hist.index[-1], inception)
    if rebalance:
        orders, scale = strategy.plan_rebalance(ledger, pos, hist, fill, nav_now, date)
        ledger.set("exposure_scale", scale)
    else:
        orders = strategy.plan_risk(ledger, pos, hist, fill, nav_now, date)

    trade_ids = _execute(ledger, orders, fill, nav_now, d, strategy.min_cash,
                         getattr(strategy, "cost_bps", None))

    # finish each trade's fact record with post-trade weights at the fill, then explain it
    pos = ledger.positions()
    nav = ledger.cash + sum(p["shares"] * fill[t] for t, p in pos.items())
    sector_w: dict[str, float] = {}
    for t, p in pos.items():
        sector_w[strategy.sector(t)] = sector_w.get(strategy.sector(t), 0) + p["shares"] * fill[t] / nav
    long_x = sum(p["shares"] * fill[t] for t, p in pos.items() if p["shares"] > 0) / nav
    short_x = -sum(p["shares"] * fill[t] for t, p in pos.items() if p["shares"] < 0) / nav
    for tid, o in trade_ids:
        sh_after = pos[o["ticker"]]["shares"] if o["ticker"] in pos else 0
        o["facts"]["filled_at"] = at
        if ledger.name:
            o["facts"]["strategy"] = config.SLEEVE_NAMES.get(ledger.name, ledger.name)
        o["facts"]["weight_after"] = round(sh_after * fill[o["ticker"]] / nav, 4)
        o["facts"]["sector_net_weight_after"] = round(sector_w.get(o["facts"]["sector"], 0.0), 4)
        o["facts"]["fund_nav_after"] = round(nav, 2)
        if config.long_short():
            o["facts"]["fund_gross_exposure_after"] = round(long_x + short_x, 4)
            o["facts"]["fund_net_exposure_after"] = round(long_x - short_x, 4)
        ledger.db.execute("UPDATE trades SET facts=? WHERE id=?", (json.dumps(o["facts"], default=float), tid))
        ledger.set_rationale(tid, explain(o["facts"]))

    ledger.set("fill_prices", json.dumps({t: float(fill[t]) for t in [*pos, config.BENCHMARK]}))
    ledger.set("opened", d)
    return {"trades": len(trade_ids), "rebalance": rebalance}


def _provisional_nav(ledger, d, strategy=DEFAULT_STRATEGY) -> float:
    """Morning snapshot at the opening fills, replaced by the real close in the evening run."""
    fill = json.loads(ledger.get("fill_prices", "{}"))
    pos = ledger.positions()
    invested = sum(p["shares"] * fill[t] for t, p in pos.items())
    nav = ledger.cash + invested
    ledger.clear_day(d)
    ledger.add_nav(d, nav, ledger.cash, invested, float(fill.get(config.BENCHMARK, float("nan"))))
    for t, p in pos.items():
        v = p["shares"] * fill[t]
        ledger.add_holding(d, t, p["shares"], fill[t], v, v / nav, strategy.sector(t))
    ledger.set("provisional", d)
    return nav


def _close(ledger, today, yday, d, members, strategy=DEFAULT_STRATEGY) -> float:
    """Intraday P&L (open -> close), then the end-of-day NAV, holdings and benchmarks."""
    fill = json.loads(ledger.get("fill_prices", "{}"))
    pos = ledger.positions()
    for t, p in pos.items():
        move = p["shares"] * (today[t] - fill.get(t, today[t]))
        if abs(move) > 1e-9:
            ledger.add_pnl(d, t, move, book_of(t, p["shares"]))
    ledger.clear_day(d)
    invested = sum(p["shares"] * today[t] for t, p in pos.items())
    nav = ledger.cash + invested
    ledger.add_nav(d, nav, ledger.cash, invested, float(today[config.BENCHMARK]))
    for t, p in pos.items():
        v = p["shares"] * today[t]
        ledger.add_holding(d, t, p["shares"], float(today[t]), v, v / nav, strategy.sector(t))
    if not ledger.name:
        _record_benchmarks(ledger, d, today, yday, members, ledger.get("inception") == d)
    ledger.set("provisional", "")
    return nav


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
    m = {"rank": int(r["rank"]), "n_scored": int(len(scores)),
         "n_eligible": int(scores["uptrend"].sum()), "n_short_candidates": int((~scores["uptrend"]).sum()),
         "score": round(float(r["score"]), 3),
         "momentum_12_1": round(float(r["momentum"]), 4), "volatility": round(float(r["volatility"]), 4),
         "prev_close": round(float(r["last_close"]), 2), "ma200": round(float(r["ma200"]), 2),
         "above_200d_ma": bool(r["uptrend"])}
    if pd.notna(r["elig_rank"]):
        m.update({"eligible_rank": int(r["elig_rank"]), "buy_rank_limit": config.N_HOLDINGS,
                  "sell_buffer_rank": config.BUFFER_RANK})
    if pd.notna(r.get("short_rank")):
        m.update({"short_rank": int(r["short_rank"]), "short_rank_limit": config.N_SHORTS,
                  "cover_buffer_rank": config.SHORT_BUFFER_RANK})
    return m


def _plan_rebalance(pos, hist, today, nav, members):
    scores = score_universe(hist, members)
    longs, long_reasons = select(scores, held=[t for t, p in pos.items() if p["shares"] > 0])
    shorts, short_reasons = ([], {})
    if config.long_short():
        shorts, short_reasons = select_shorts(
            scores, held=[t for t, p in pos.items() if p["shares"] < 0 and t != config.BENCHMARK])

    # target weights; a provisional hedge is included only to estimate the book's volatility
    tw, sw = config.target_weight(), config.short_weight()
    stock_target = {t: tw for t in longs} | {t: -sw for t in shorts}
    net_pre = tw * len(longs) - sw * len(shorts)
    hedging = config.long_short() and config.USE_INDEX_HEDGE
    provisional = dict(stock_target)
    if hedging and net_pre > config.NET_MAX:
        provisional[config.BENCHMARK] = -(net_pre - config.NET_MAX)
    scale, est_vol = exposure_scale(hist, provisional)
    stock_target = {t: w * scale for t, w in stock_target.items()}

    book = {"exposure_scale": round(scale, 3)}
    if config.USE_VOL_TARGET:
        book.update({"vol_target": config.TARGET_VOL, "book_vol_estimate": round(est_vol, 4)})

    orders, planned = [], {}
    # close stocks that are no longer wanted (or would flip side)
    for t, p in pos.items():
        if t == config.BENCHMARK:
            continue
        w = stock_target.get(t)
        if w is None or (w > 0) != (p["shares"] > 0):
            if p["shares"] > 0:
                rule, reason = "exit_long", long_reasons.get(t, "it left the index or lacks enough price history")
            else:
                rule, reason = "cover_short", short_reasons.get(t, "it left the index or lacks enough price history")
            orders.append(_order(t, -p["shares"], p["shares"], rule, {
                **_metrics(scores, t), "reason": reason,
                "weight_before": round(p["shares"] * today[t] / nav, 4)}))
    # open or resize the stocks in the target book; record where each will actually end up
    for t, w in stock_target.items():
        price = float(today[t])
        target_sh = int(math.trunc(w * nav / price))
        cur = pos[t]["shares"] if t in pos and (pos[t]["shares"] > 0) == (w > 0) else 0
        cur_w = cur * price / nav
        facts = {**_metrics(scores, t), **book, "target_weight": round(w, 4), "weight_before": round(cur_w, 4)}
        rule = "new_long" if w > 0 else "new_short"
        if cur == 0:
            orders.append(_order(t, target_sh, 0, rule, facts))
            planned[t] = target_sh * price / nav
        elif abs(cur_w - w) > config.TRADE_THRESHOLD and target_sh != cur:
            orders.append(_order(t, target_sh - cur, cur, "resize", facts))
            planned[t] = target_sh * price / nav
        else:
            planned[t] = cur_w

    # size the index hedge from the book as it will actually stand after these trades
    planned_long = sum(w for w in planned.values() if w > 0)
    planned_short = -sum(w for w in planned.values() if w < 0)
    net_planned = planned_long - planned_short
    hedge_w = max(0.0, net_planned - config.NET_MAX) if hedging else 0.0
    xp = float(today[config.BENCHMARK])
    cur_h = pos[config.BENCHMARK]["shares"] if config.BENCHMARK in pos else 0
    target_h = -int(math.trunc(hedge_w * nav / xp))
    hedge_facts = {**book, "planned_long_exposure": round(planned_long, 4),
                   "planned_short_exposure": round(planned_short + hedge_w, 4),
                   "net_exposure_before_hedge": round(net_planned, 4), "net_exposure_limit": config.NET_MAX,
                   "hedge_weight": round(-hedge_w, 4), "target_weight": round(-hedge_w, 4),
                   "weight_before": round(cur_h * xp / nav, 4)}
    if target_h == 0 and cur_h:
        orders.append(_order(config.BENCHMARK, -cur_h, cur_h, "hedge",
                             {**hedge_facts, "reason": "net exposure is now within its limit without a hedge"}))
    elif target_h != cur_h and abs(target_h - cur_h) * xp / nav > 0.005:
        orders.append(_order(config.BENCHMARK, target_h - cur_h, cur_h, "hedge", hedge_facts))
    return orders, scale


def _plan_risk(pos, hist, today, nav_now, cash, scale=1.0):
    """Daily checks, decided on YESTERDAY's closes, filled at today's open."""
    tw, sw = config.target_weight() * scale, config.short_weight() * scale
    y_nav = cash + sum(p["shares"] * hist[t].ffill().iloc[-1] for t, p in pos.items())
    orders = []
    for t, p in pos.items():
        if t == config.BENCHMARK:
            continue                                        # the hedge only changes at rebalances
        y = float(hist[t].ffill().iloc[-1])
        best = float(p["peak_close"])
        y_w = p["shares"] * y / y_nav
        if p["shares"] > 0:
            drop = 1 - y / best
            if config.USE_TRAILING_STOP and drop >= config.TRAILING_STOP:
                orders.append(_order(t, -p["shares"], p["shares"], "trailing_stop", {
                    "peak_close_since_purchase": round(best, 2), "prev_close": round(y, 2),
                    "drop_from_peak": round(drop, 4), "stop_level": config.TRAILING_STOP,
                    "weight_before": round(p["shares"] * today[t] / nav_now, 4)}))
            elif y_w > config.TRIM_TRIGGER:
                keep = math.floor(tw * nav_now / today[t])
                orders.append(_order(t, keep - p["shares"], p["shares"], "trim", {
                    "weight_before": round(y_w, 4), "trim_trigger": config.TRIM_TRIGGER,
                    "target_weight": round(tw, 4)}))
        else:
            rise = y / best - 1
            if rise >= config.SHORT_STOP:
                orders.append(_order(t, -p["shares"], p["shares"], "short_stop", {
                    "low_close_since_short": round(best, 2), "prev_close": round(y, 2),
                    "rise_from_low": round(rise, 4), "stop_level": config.SHORT_STOP,
                    "weight_before": round(y_w, 4)}))
            elif -y_w > config.SHORT_TRIM:
                keep = -math.floor(sw * nav_now / today[t])
                orders.append(_order(t, keep - p["shares"], p["shares"], "short_trim", {
                    "weight_before": round(y_w, 4), "short_trim_limit": config.SHORT_TRIM,
                    "target_weight": round(-sw, 4)}))
    return orders


def _order(t, delta, current, rule, facts):
    """delta = change in signed shares (+ buys, - sells); current = signed shares before."""
    delta = int(delta)
    long_side = (current + delta > 0) if current == 0 else (current > 0)
    action = ACTION[(1 if delta > 0 else -1, long_side)]
    return {"ticker": t, "delta": delta, "action": action, "rule": rule,
            "facts": {"ticker": t, "sector": sector(t), "action": action, "side": action,
                      "position": "hedge" if t == config.BENCHMARK else ("long" if long_side else "short"),
                      "rule": rule, "rule_description": RULE_TEXT[rule], **facts}}


# ---------------------------------------------------------------- execution
def _execute(ledger: Ledger, orders, today, nav, d, min_cash=True, cost_bps=None):
    """Sells and short sales first (they raise cash), then covers, then long buys."""
    flat_bps = config.COST_BPS if cost_bps is None else cost_bps
    cost_rate = flat_bps / 10_000
    done = []
    first = [o for o in orders if o["delta"] < 0]
    covers = [o for o in orders if o["delta"] > 0 and o["action"] == "COVER"]
    buys = sorted((o for o in orders if o["delta"] > 0 and o["action"] == "BUY"),
                  key=lambda o: o["facts"].get("eligible_rank", 999))
    for o in first + covers + buys:
        t = o["ticker"]
        px = float(today[t])
        p = ledger.positions().get(t)
        cur = p["shares"] if p else 0
        delta = o["delta"]
        if o["action"] in ("SELL", "COVER"):                 # closing trades never flip the side
            delta = max(delta, -cur) if cur > 0 else min(delta, -cur)
        if o["action"] == "BUY" and min_cash:                # long buys must leave the cash buffer
            spendable = ledger.cash - config.MIN_CASH * nav
            delta = min(delta, math.floor(max(spendable, 0) / (px * (1 + cost_rate))))
            if delta < o["delta"]:
                o["facts"]["note"] = f"order cut from {o['delta']} to {delta} shares by the 2% minimum-cash rule"
        cap = costs.max_shares(t, px, d)                    # orders cut to 10% of daily volume
        if cap is not None and abs(delta) > cap:
            o["facts"]["note"] = (f"order cut from {abs(delta)} to {cap} shares: at most "
                                  f"{config.MAX_ADV_SHARE:.0%} of the stock's average daily trading volume")
            delta = cap if delta > 0 else -cap
        if delta < 0 and cur <= 0:                           # a new or larger short needs shares to borrow
            avail = costs.borrow_available(t, d)
            if avail is not None and -delta > avail:
                o["facts"]["note"] = (f"short cut from {-delta} to {avail} shares: only {avail} available "
                                      "to borrow (Interactive Brokers short-stock list)")
                delta = -avail
        if delta == 0:
            continue
        value = abs(delta) * px
        cost, breakdown = costs.order_cost(t, delta, px, d, flat_bps)
        o["facts"]["cost_detail"] = breakdown
        ledger.cash = ledger.cash - delta * px - cost
        new = cur + delta
        if p and abs(new) > abs(cur):                        # adding to the same side: average in
            avg = (abs(cur) * p["avg_cost"] + value) / abs(new)
            best = max(p["peak_close"], px) if new > 0 else min(p["peak_close"], px)
            ledger.upsert_position(t, new, avg, p["entry_date"], best)
        elif p:
            if p["avg_cost"]:
                r = px / p["avg_cost"] - 1
                o["facts"]["realized_return"] = round(r if cur > 0 else -r, 4)
                o["facts"]["avg_cost"] = round(float(p["avg_cost"]), 6)
            ledger.upsert_position(t, new, p["avg_cost"], p["entry_date"], p["peak_close"])
        else:
            ledger.upsert_position(t, new, px, d, px)
        done.append(_record(ledger, o, abs(delta), px, value, cost, d))
    return done


def _record(ledger, o, sh, px, value, cost, d):
    o["shares"] = sh
    o["facts"].update({"date": d, "shares": sh, "fill_price": round(px, 2),
                       "trade_value": round(value, 2), "trading_cost": round(cost, 2)})
    tid = ledger.add_trade({"date": d, "ticker": o["ticker"], "side": o["action"], "shares": sh,
                            "price": px, "value": value, "cost": cost, "rule": o["rule"],
                            "facts": o["facts"]})
    return tid, o


def has_open(opens: pd.DataFrame | None, date: pd.Timestamp) -> bool:
    """True once Yahoo has today's opening prices (i.e. the market has opened)."""
    return opens is not None and date in opens.index and opens.loc[date].notna().mean() > 0.5
