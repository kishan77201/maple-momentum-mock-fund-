"""Interactive Brokers paper account: mirror the fund's positions, read real fills, reconcile.

How a day works once the account is connected (the IBKR_USERNAME and
IBKR_PASSWORD repository secrets are set):

Evening, after the close (daily.yml, `run.py broker sync`):
  1. Reconcile: compare the ledger's positions (all four strategies netted per
     ticker) with the paper account's positions, and today's broker fills with
     the opening prices the ledger used. Saved to data/broker/recon.json.
  2. Plan tomorrow: run tomorrow's morning trading on a throwaway copy of the
     ledger, using today's closes as a stand-in for tomorrow's open. That gives
     the positions the rules will want after tomorrow's open.
  3. Send market-on-open orders for the difference between those targets and
     the paper account's positions. They fill in the opening auction at 9:30 am,
     the same moment the ledger's own trades are priced.

Morning, after the open (morning.yml, `run.py broker fills`):
  4. Read today's executions (average price, shares and commission per ticker)
     into data/broker/fills-YYYY-MM-DD.json. In "live" mode, from
     BROKER_LIVE_START, the ledger uses these real fill prices instead of
     Yahoo's opening prices for the tickers the broker traded.

Because every evening's orders are "target minus what the account holds", any
small gap (a rejected short, a share-count difference from a different opening
price) is corrected the next day. The broker never decides anything: the rules
still decide every trade.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile

import pandas as pd

import config
from costs import ib_symbol

# TSX market holidays (closed all day). Orders sent before one of these wait for the next open.
TSX_HOLIDAYS = {"2026-12-25", "2026-12-28", "2027-01-01", "2027-02-15", "2027-03-26", "2027-05-24",
                "2027-07-01", "2027-08-02", "2027-09-06", "2027-10-11", "2027-12-27", "2027-12-28"}


def next_trading_day(d: pd.Timestamp) -> pd.Timestamp:
    n = pd.Timestamp(d) + pd.offsets.BDay(1)
    while n.strftime("%Y-%m-%d") in TSX_HOLIDAYS:
        n += pd.offsets.BDay(1)
    return n.normalize()


def enabled() -> bool:
    return config.BROKER_MODE in ("shadow", "live") and bool(os.environ.get("IBKR_USERNAME"))


def live_on(d) -> bool:
    """True when the books use the broker's real fills on day d."""
    return config.BROKER_MODE == "live" and pd.Timestamp(d) >= pd.Timestamp(config.BROKER_LIVE_START)


def phase_db(d: pd.Timestamp) -> tuple[str, str] | None:
    """(phase name, database) that trades on day d, or None before the beta."""
    if d >= pd.Timestamp(config.LIVE_START):
        return "live", config.DB_PATH
    if config.BETA_START and d >= pd.Timestamp(config.BETA_START):
        return "beta", config.BETA_DB
    return None


def _path(name: str) -> str:
    os.makedirs(config.BROKER_DIR, exist_ok=True)
    return os.path.join(config.BROKER_DIR, name)


def _save(name: str, obj) -> str:
    p = _path(name)
    with open(p, "w") as fh:
        json.dump(obj, fh, indent=1, default=float)
    return p


def _load(name: str, default=None):
    p = _path(name)
    if not os.path.exists(p):
        return default
    with open(p) as fh:
        return json.load(fh)


# ---------------------------------------------------------------- ledger side
def ledger_positions(db: str) -> dict[str, int]:
    """Net shares per ticker across all strategies (the account holds one netted book)."""
    import sqlite3
    if not os.path.exists(db):
        return {}
    con = sqlite3.connect(db)
    try:
        rows = con.execute("SELECT ticker, SUM(shares) FROM positions GROUP BY ticker").fetchall()
    finally:
        con.close()
    return {t: int(s) for t, s in rows if s}


def plan_targets(prices: pd.DataFrame, today: pd.Timestamp, explain) -> tuple[str, dict[str, int]] | None:
    """Positions the rules will hold after the next trading day's open: run that morning on a copy of the ledger."""
    nxt = next_trading_day(today)
    ph = phase_db(nxt)
    if ph is None:
        return None
    name, db = ph
    tmpdir = tempfile.mkdtemp()
    try:
        tmp = os.path.join(tmpdir, "dry.db")
        if os.path.exists(db):
            shutil.copy(db, tmp)
        from ledger import Ledger
        led = Ledger(tmp)
        hist = prices[prices.index <= today]
        stand_in = pd.DataFrame([hist.ffill().iloc[-1].values], index=[nxt], columns=hist.columns)
        if config.multi():
            from fund import run_fund_day
            run_fund_day(led, hist, nxt, explain, stand_in, "open", desk_phase=None)
        else:
            from engine import run_day
            run_day(led, hist, nxt, explain, stand_in, "open")
        led.db.close()
        return nxt.strftime("%Y-%m-%d"), ledger_positions(tmp)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def orders_from(targets: dict[str, int], held: dict[str, int]) -> list[dict]:
    """Orders that take the account from `held` to `targets` (sells and shorts first)."""
    out = []
    for t in sorted(set(targets) | set(held)):
        diff = int(targets.get(t, 0)) - int(held.get(t, 0))
        if diff:
            out.append({"ticker": t, "action": "BUY" if diff > 0 else "SELL", "shares": abs(diff)})
    return sorted(out, key=lambda o: o["action"] != "SELL")


def reconcile(db: str, held: dict[str, int], fills: dict, opens_used: dict, date: str) -> dict:
    """Position breaks and fill slippage for one day; appended to data/broker/recon.json."""
    book = ledger_positions(db)
    breaks = []
    for t in sorted(set(book) | set(held)):
        a, b = book.get(t, 0), held.get(t, 0)
        if a != b:
            breaks.append({"ticker": t, "ledger": a, "broker": b, "diff": b - a})
    slip = []
    for t, f in fills.items():
        ref = opens_used.get(t)
        if ref:
            side = 1 if f["shares"] > 0 else -1                 # paying more on a buy is worse
            slip.append({"ticker": t, "shares": f["shares"], "broker_px": round(f["avg_price"], 4),
                         "ledger_px": round(ref, 4), "commission": f.get("commission"),
                         "slippage_bps": round(side * (f["avg_price"] / ref - 1) * 1e4, 2)})
    gross_book = sum(abs(v) for v in book.values()) or 1
    day = {"date": date, "positions_ledger": len(book), "positions_broker": len(held),
           "breaks": breaks, "shares_off_pct": round(sum(abs(x["diff"]) for x in breaks) / gross_book, 4),
           "fills": slip,
           "avg_slippage_bps": round(sum(s["slippage_bps"] for s in slip) / len(slip), 2) if slip else None,
           "commissions": round(sum(s["commission"] or 0 for s in slip), 2) if slip else 0.0,
           "mode": "live" if live_on(date) else "shadow"}
    hist = [h for h in _load("recon.json", []) if h["date"] != date][-249:]
    hist.append(day)
    _save("recon.json", hist)
    return day


def apply_fills(opens: pd.DataFrame | None, date: pd.Timestamp) -> pd.DataFrame | None:
    """Live mode: replace Yahoo opening prices with the broker's real fill prices for today."""
    if opens is None or not live_on(date):
        return opens
    fills = _load(f"fills-{date:%Y-%m-%d}.json", {})
    if not fills or date not in opens.index:
        return opens
    opens = opens.copy()
    for t, f in fills.items():
        if t in opens.columns and f.get("avg_price"):
            opens.loc[date, t] = float(f["avg_price"])
    print(f"  broker: {len(fills)} opening price(s) replaced by Interactive Brokers fills")
    return opens


# ---------------------------------------------------------------- IBKR side
class IBKR:
    """Thin wrapper over ib_async. Imported only when the account is connected."""

    def __init__(self, tickers: list[str]):
        from ib_async import IB
        self.ib = IB()
        self.ib.connect(config.BROKER_HOST, config.BROKER_PORT, clientId=config.BROKER_CLIENT_ID, timeout=60)
        self.by_ib = {(ib_symbol(t), "CAD" if t.endswith(".TO") else "USD"): t for t in tickers}

    def close(self):
        self.ib.disconnect()

    def contract(self, t: str):
        from ib_async import Stock
        if t.endswith(".TO"):
            return Stock(ib_symbol(t), "SMART", "CAD", primaryExchange="TSE")
        return Stock(ib_symbol(t), "SMART", "USD")

    def _ticker(self, c) -> str | None:
        sym = c.symbol.replace(" ", ".")
        return self.by_ib.get((sym, c.currency))

    def positions(self) -> dict[str, int]:
        out = {}
        for p in self.ib.positions():
            t = self._ticker(p.contract)
            if t and int(p.position):
                out[t] = out.get(t, 0) + int(p.position)
        return out

    def fills_today(self) -> dict:
        """{ticker: {shares (signed), avg_price, commission}} from today's executions."""
        agg = {}
        for f in self.ib.fills():
            t = self._ticker(f.contract)
            if not t:
                continue
            sh = f.execution.shares * (1 if f.execution.side == "BOT" else -1)
            a = agg.setdefault(t, {"shares": 0, "value": 0.0, "commission": 0.0})
            a["shares"] += sh
            a["value"] += f.execution.shares * f.execution.price
            if f.commissionReport and f.commissionReport.commission < 1e8:
                a["commission"] += f.commissionReport.commission
        return {t: {"shares": a["shares"], "commission": round(a["commission"], 2),
                    "avg_price": a["value"] / max(abs(a["shares"]), 1) if a["shares"] else None}
                for t, a in agg.items() if a["shares"]}

    def send_on_open(self, orders: list[dict]) -> list[dict]:
        """Cancel stale open orders, then send market-on-open orders (plain market orders if refused)."""
        from ib_async import MarketOrder
        self.ib.reqGlobalCancel()
        self.ib.sleep(2)
        sent = []
        for o in orders:
            c = self.contract(o["ticker"])
            if not self.ib.qualifyContracts(c):
                sent.append({**o, "status": "no contract"})
                continue
            tr = self.ib.placeOrder(c, MarketOrder(o["action"], o["shares"], tif="OPG"))
            self.ib.sleep(1)
            if tr.orderStatus.status in ("Cancelled", "ApiCancelled", "Inactive"):
                tr = self.ib.placeOrder(c, MarketOrder(o["action"], o["shares"], tif="DAY"))
                self.ib.sleep(1)
                sent.append({**o, "status": tr.orderStatus.status, "type": "MKT DAY (on-open refused)"})
            else:
                sent.append({**o, "status": tr.orderStatus.status, "type": "MOO"})
        return sent


def _tickers() -> list[str]:
    from data import tickers_needed
    return tickers_needed()


def cmd_fills(today: pd.Timestamp) -> None:
    """Morning: save today's executions."""
    ib = IBKR(_tickers())
    try:
        fills = ib.fills_today()
    finally:
        ib.close()
    p = _save(f"fills-{today:%Y-%m-%d}.json", fills)
    print(f"  broker: {len(fills)} ticker(s) filled at the open -> {p}")


def cmd_sync(prices: pd.DataFrame, today: pd.Timestamp, explain, opens: pd.DataFrame | None) -> None:
    """Evening: reconcile today, then send tomorrow's on-open orders."""
    ib = IBKR(_tickers())
    try:
        held = ib.positions()
        d = today.strftime("%Y-%m-%d")
        ph = phase_db(today)
        if ph:
            fills = _load(f"fills-{d}.json", {}) or ib.fills_today()
            used = ({} if opens is None or today not in opens.index
                    else {t: float(v) for t, v in opens.loc[today].dropna().items()})
            day = reconcile(ph[1], held, fills, used, d)
            print(f"  broker: {d} reconciled: {len(day['breaks'])} position break(s), "
                  f"average slippage {day['avg_slippage_bps']} bp")
        plan = plan_targets(prices, today, explain)
        if plan is None:
            print("  broker: nothing to send (before the beta)")
            return
        nxt, targets = plan
        orders = orders_from(targets, held)
        sent = ib.send_on_open(orders)
        _save("orders-latest.json", {"for": nxt, "sent_at": pd.Timestamp.now(tz="America/Toronto").isoformat(),
                                     "orders": sent})
        print(f"  broker: {len(sent)} on-open order(s) sent for {nxt}")
    finally:
        ib.close()


def status() -> dict:
    """Summary for the HQ: latest reconciliation and the last 20 days."""
    hist = _load("recon.json", [])
    last = hist[-1] if hist else None
    orders = _load("orders-latest.json", {})
    return {"mode": config.BROKER_MODE, "live_start": config.BROKER_LIVE_START, "latest": last,
            "history": [{k: h[k] for k in ("date", "shares_off_pct", "avg_slippage_bps", "commissions", "mode")}
                        for h in hist[-20:]],
            "next_orders": {"for": orders.get("for"), "count": len(orders.get("orders", []))} if orders else None}
