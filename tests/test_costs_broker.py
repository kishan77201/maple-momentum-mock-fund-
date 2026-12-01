"""Per-stock costs and borrow, and the Interactive Brokers mirror (without a live connection)."""
import json
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import broker  # noqa: E402
import config  # noqa: E402
import costs  # noqa: E402
from data import demo_prices  # noqa: E402
from fund import run_fund_day  # noqa: E402
from ledger import Ledger  # noqa: E402
from rationale import template  # noqa: E402

PRICES = demo_prices(end="2024-12-31")

SHORT_FILE = """#BOF|2026.12.01|09:15:02
#SYM|CUR|NAME|CON|ISIN|REBATERATE|FEERATE|AVAILABLE|
RY|CAD|ROYAL BANK OF CANADA|4458964|CA7800871021|1.9|0.25|>10000000|
GIB.A|CAD|CGI INC|5440968|CA12532H1047|1.5|0.30|400000|
BIP.UN|CAD|BROOKFIELD INFRA|123|X|0.2|4.75|1200|
#EOF|3
"""


@pytest.fixture
def liquidity(monkeypatch):
    monkeypatch.setattr(config, "COST_MODEL", "liquidity")
    monkeypatch.setattr(config, "COST_MODEL_START", "2000-01-01")


def test_symbols_and_short_file():
    assert costs.ib_symbol("RY.TO") == "RY" and costs.ib_symbol("GIB-A.TO") == "GIB.A"
    assert costs.ib_symbol("BIP-UN.TO") == "BIP.UN" and costs.ib_symbol("SPY") == "SPY"
    snap = costs.borrow_snapshot({"canada": SHORT_FILE}, ["RY.TO", "GIB-A.TO", "BIP-UN.TO", "TD.TO"], "2026-12-01")
    got = snap.set_index("ticker")
    assert list(got.index) == ["RY.TO", "GIB-A.TO", "BIP-UN.TO"]            # TD missing from the file
    assert got.loc["RY.TO", "available"] == 10_000_000 and got.loc["BIP-UN.TO", "fee_rate"] == 4.75


def test_commissions_follow_ibkr_fixed_rates():
    assert costs.commission("RY.TO", 50, 50 * 150) == 1.00                    # CAD minimum
    assert costs.commission("RY.TO", 2000, 2000 * 150) == 20.00               # 1 cent a share
    assert costs.commission("ABC.TO", 1000, 1000 * 0.10) == 0.50             # capped at 0.5% of value
    assert costs.commission("SPY", 1000, 1000 * 600) == 5.00                  # half a US cent a share


def test_flat_before_start_and_liquidity_after(liquidity, monkeypatch):
    t = "RY.TO"
    c_flat, b_flat = costs.order_cost(t, 100, 100.0, "1999-12-31", 10)
    assert b_flat["cost_model"] == "flat" and abs(c_flat - 10.0) < 1e-9
    small, b1 = costs.order_cost(t, 100, 100.0, "2024-06-03", 10)
    big, b2 = costs.order_cost(t, 100_000, 100.0, "2024-06-03", 10)
    assert b1["cost_model"] == "liquidity"
    assert b2["impact_bps"] > b1["impact_bps"] > 0                           # bigger order, more impact
    assert b2["cost_bps"] <= config.MAX_ORDER_COST_BPS + 1
    assert costs.max_shares(t, 100.0, "2024-06-03") >= 1


def test_borrow_fee_and_availability(liquidity, tmp_path, monkeypatch):
    path = tmp_path / "borrow.csv"
    pd.DataFrame([{"date": "2024-06-02", "ticker": "BIP-UN.TO", "fee_rate": 4.75, "available": 1200},
                  {"date": "2024-01-02", "ticker": "RY.TO", "fee_rate": 0.25, "available": 1e7}]).to_csv(path, index=False)
    monkeypatch.setattr(config, "BORROW_FILE", str(path))
    assert costs.borrow_rate("BIP-UN.TO", "2024-06-03") == pytest.approx(0.0475)
    assert costs.borrow_available("BIP-UN.TO", "2024-06-03") == 1200
    assert costs.borrow_rate("BIP-UN.TO", "2024-06-02") == config.BORROW_COST   # only snapshots from before the day
    assert costs.borrow_rate("RY.TO", "2024-06-03") == config.BORROW_COST       # too old: flat fallback
    assert costs.borrow_available("TD.TO", "2024-06-03") is None


def test_fund_runs_with_liquidity_costs(liquidity, tmp_path):
    led = Ledger(str(tmp_path / "l.db"))
    for d in PRICES.index[(PRICES.index >= "2023-02-01") & (PRICES.index <= "2023-03-31")]:
        run_fund_day(led, PRICES, d, template)
    tr = pd.read_sql("SELECT cost, value, facts FROM trades", led.db)
    assert len(tr) > 20 and (tr["cost"] > 0).all()
    detail = [json.loads(f)["cost_detail"] for f in tr["facts"]]
    assert all(x["cost_model"] == "liquidity" for x in detail)
    assert all(x["commission"] >= 0.5 for x in detail)


def test_orders_and_reconciliation(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BROKER_DIR", str(tmp_path / "broker"))
    orders = broker.orders_from({"RY.TO": 100, "SPY": -10}, {"RY.TO": 40, "TD.TO": 5})
    assert orders[0]["action"] == "SELL"                                      # sells and shorts go first
    assert {(o["ticker"], o["action"], o["shares"]) for o in orders} == {
        ("RY.TO", "BUY", 60), ("SPY", "SELL", 10), ("TD.TO", "SELL", 5)}
    led = Ledger(str(tmp_path / "f.db"))
    for d in PRICES.index[(PRICES.index >= "2023-02-01") & (PRICES.index <= "2023-02-10")]:
        run_fund_day(led, PRICES, d, template)
    led.db.close()
    book = broker.ledger_positions(str(tmp_path / "f.db"))
    held = dict(book)
    t0 = next(iter(held))
    held[t0] += 7
    day = broker.reconcile(str(tmp_path / "f.db"), held, {t0: {"shares": 7, "avg_price": 101.0, "commission": 1.0}},
                           {t0: 100.0}, "2023-02-10")
    assert day["breaks"] == [{"ticker": t0, "ledger": book[t0], "broker": book[t0] + 7, "diff": 7}]
    assert day["fills"][0]["slippage_bps"] == pytest.approx(100.0)            # paid 1% above the open on a buy
    assert broker.status()["latest"]["date"] == "2023-02-10"


def test_plan_targets_uses_a_copy(tmp_path, monkeypatch):
    db = str(tmp_path / "beta.db")
    monkeypatch.setattr(config, "BETA_DB", db)
    monkeypatch.setattr(config, "BETA_START", "2023-02-01")
    monkeypatch.setattr(config, "LIVE_START", "2030-01-01")
    led = Ledger(db)
    days = PRICES.index[(PRICES.index >= "2023-02-01") & (PRICES.index <= "2023-02-28")]
    for d in days:
        run_fund_day(led, PRICES, d, template)
    led.db.close()
    before = broker.ledger_positions(db)
    nxt, targets = broker.plan_targets(PRICES, days[-1], template)
    assert nxt == "2023-03-01" and targets
    assert broker.ledger_positions(db) == before                              # the real ledger is untouched
    assert targets != before                                                  # month start: a rebalance is planned


def test_holidays_and_live_fills(tmp_path, monkeypatch):
    assert broker.next_trading_day(pd.Timestamp("2026-12-24")) == pd.Timestamp("2026-12-29")
    assert broker.next_trading_day(pd.Timestamp("2026-12-31")) == pd.Timestamp("2027-01-04")
    monkeypatch.setattr(config, "BROKER_DIR", str(tmp_path))
    monkeypatch.setattr(config, "BROKER_MODE", "live")
    day = pd.Timestamp("2027-01-05")
    (tmp_path / "fills-2027-01-05.json").write_text(json.dumps({"RY.TO": {"shares": 10, "avg_price": 151.25}}))
    opens = pd.DataFrame({"RY.TO": [150.0], "TD.TO": [90.0]}, index=[day])
    out = broker.apply_fills(opens, day)
    assert out.loc[day, "RY.TO"] == 151.25 and out.loc[day, "TD.TO"] == 90.0
    monkeypatch.setattr(config, "BROKER_MODE", "shadow")
    assert broker.apply_fills(opens, day).loc[day, "RY.TO"] == 150.0          # shadow mode never changes the books
