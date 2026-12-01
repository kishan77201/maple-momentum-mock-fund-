"""Multi-strategy fund: runs each strategy sleeve on its own capital and adds them up.

Capital split (config.SLEEVES): global macro 35%, quantitative trading 30%,
long/short equity 20%, merger arbitrage 15%. Sleeve capital is reset to these
shares on the first trading day of each quarter, before that day's trading.
"""
from __future__ import annotations

import pandas as pd

import config
from engine import EquityLongShort, _fill_prices, _record_benchmarks, run_day
from ledger import Ledger
from macro import GlobalMacro, TrendFollowing
from merger import MergerArb
from universe import members_on

STRATEGIES = {"macro": GlobalMacro(), "quant": TrendFollowing(), "equity_ls": EquityLongShort(),
              "merger_arb": MergerArb()}


def sleeves(base: Ledger) -> dict[str, Ledger]:
    return {k: base.sleeve(k, capital=w * config.START_CAPITAL) for k, w in config.SLEEVES.items()}


def _quarter_start(date: pd.Timestamp, prev: pd.Timestamp) -> bool:
    return date.quarter != prev.quarter or date.year != prev.year


def _reset_capital(base: Ledger, d: str) -> None:
    """Move cash between sleeves so each is back at its target share of the fund (yesterday's close)."""
    rows = base.db.execute("SELECT sleeve, nav FROM sleeve_nav WHERE date=(SELECT MAX(date) FROM sleeve_nav "
                           "WHERE date < ?)", (d,)).fetchall()
    navs = {r["sleeve"]: r["nav"] for r in rows if r["sleeve"] in config.SLEEVES}
    if len(navs) != len(config.SLEEVES):
        return
    total = sum(navs.values())
    for k, w in config.SLEEVES.items():
        move = round(w * total - navs[k], 2)
        if abs(move) >= 1:
            led = base.sleeve(k)
            led.cash = led.cash + move
            base.db.execute("INSERT INTO transfers VALUES (?,?,?)", (d, k, move))


def run_fund_day(base: Ledger, prices: pd.DataFrame, date: pd.Timestamp, explain,
                 opens: pd.DataFrame | None = None, stage: str = "full", desk_phase: str | None = None) -> dict:
    d = date.strftime("%Y-%m-%d")
    hist = prices.loc[prices.index < date]
    yday = hist.ffill().iloc[-1]
    inception = base.get("inception") is None
    if inception:
        base.set("inception", d)
    elif base.get("opened") != d and _quarter_start(date, hist.index[-1]):
        _reset_capital(base, d)
    if not inception and base.get("opened") != d:
        _charge_costs(base, d, date, hist)
    if desk_phase and not inception and base.get("opened") != d:
        import desk                                   # simulated shocks and new investor money
        booked = desk.book_pending(base, d, desk_phase)
        if booked:
            print(f"  desk: booked {', '.join(booked)}")

    navs, trades = {}, 0
    for k, led in sleeves(base).items():
        r = run_day(led, prices, date, explain, opens, stage, STRATEGIES[k])
        navs[k], trades = r["nav"], trades + r["trades"]
    base.set("opened", d)

    nav = sum(navs.values())
    cash = sum(base.sleeve(k).cash for k in config.SLEEVES)
    for table in ("nav", "bench_daily", "sector_bench_daily"):
        base.db.execute(f"DELETE FROM {table} WHERE date=?", (d,))
    if stage == "open":
        fill, _ = _fill_prices(prices, opens, date, yday)
        base.add_nav(d, nav, cash, nav - cash, float(fill[config.BENCHMARK]))
        base.set("provisional", d)
    else:
        today = prices.loc[date].fillna(yday)
        base.add_nav(d, nav, cash, nav - cash, float(today[config.BENCHMARK]))
        _record_benchmarks(base, d, today, yday, members_on(date), inception)
        _record_sixty_forty(base, d, today, yday, inception)
        base.set("provisional", "")
    base.commit()
    return {"date": d, "nav": nav, "trades": trades, "stage": stage,
            "rebalance": inception or date.month != hist.index[-1].month}


def _perf_index(base: Ledger, before: str) -> float:
    """Growth of 1 since inception (subscriptions taken out), at the last close before `before`."""
    from report import load_series
    s = load_series(base.db)
    s = s[s.index < pd.Timestamp(before)]
    return float(s["nav"].iloc[-1] / config.START_CAPITAL) if len(s) else 1.0


def _split(base: Ledger, d: str, kind: str, amount: float) -> None:
    if abs(amount) < 0.005:
        return
    for k, w in config.SLEEVES.items():
        led = base.sleeve(k)
        led.cash = led.cash - amount * w
        led.add_fee(d, kind, amount * w)


def _charge_costs(base: Ledger, d: str, date: pd.Timestamp, hist: pd.DataFrame) -> None:
    """Operating expenses on all assets; management fees daily and performance fees each January on outside money."""
    import json
    r = base.db.execute("SELECT nav FROM nav WHERE date < ? ORDER BY date DESC LIMIT 1", (d,)).fetchone()
    if not r:
        return
    _split(base, d, "expenses", r[0] * config.OPEX_RATE / 252)
    invs = json.loads(base.get("investors", "[]"))
    if not invs:
        return
    idx = _perf_index(base, d)
    _split(base, d, "mgmt_fee", sum(i["amount"] * idx / i["idx0"] * i["mgmt"] / 252 for i in invs))
    if date.year != hist.index[-1].year:                      # first trading day of a new year
        fee = 0.0
        for i in invs:
            fee += i["perf"] * max(0.0, i["amount"] * (idx - i["hwm"]) / i["idx0"])
            i["hwm"] = max(i["hwm"], idx)
        _split(base, d, "perf_fee", fee)
        base.set("investors", json.dumps(invs))


def _record_sixty_forty(base: Ledger, d, today, yday, inception):
    """A Canadian balanced portfolio: 60% TSX 60 (XIU), 40% Canadian bonds (XBB), rebalanced daily."""
    if "XBB.TO" not in today or pd.isna(today["XBB.TO"]) or pd.isna(yday.get("XBB.TO")):
        return
    v = 100.0 if inception else float(base.get("sixty_forty", 100.0))
    if not inception:
        v *= 1 + 0.6 * (today[config.BENCHMARK] / yday[config.BENCHMARK] - 1) + 0.4 * (today["XBB.TO"] / yday["XBB.TO"] - 1)
    base.set("sixty_forty", v)
    base.add_bench(d, "SIXTY_FORTY", v)
