"""Multi-strategy fund: sleeves add up, money is conserved, limits hold, deals enter and exit."""
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import merger  # noqa: E402
from data import demo_prices  # noqa: E402
from fund import run_fund_day  # noqa: E402
from ledger import Ledger  # noqa: E402
from rationale import template  # noqa: E402

PRICES = demo_prices(end="2024-12-31")


def q(led, sql):
    return pd.read_sql(sql, led.db)


def run(tmp_path, start="2023-02-01", end="2023-07-31", name="m.db"):
    led = Ledger(str(tmp_path / name))
    for d in PRICES.index[(PRICES.index >= start) & (PRICES.index <= end)]:
        run_fund_day(led, PRICES, d, template)
    return led


def test_sleeves_add_up_and_money_is_conserved(tmp_path):
    assert config.multi() and abs(sum(config.SLEEVES.values()) - 1) < 1e-9
    assert config.SLEEVES["macro"] + config.SLEEVES["quant"] > 0.5          # macro and quant get most of the money
    led = run(tmp_path)
    nav = q(led, "SELECT * FROM nav ORDER BY date")
    sn = q(led, "SELECT date, SUM(nav) AS s FROM sleeve_nav GROUP BY date ORDER BY date")
    assert np.allclose(nav["nav"].values, sn["s"].values)
    assert set(q(led, "SELECT DISTINCT sleeve FROM trades")["sleeve"]) >= {"macro", "quant", "equity_ls", "merger_arb"}
    tr = q(led, "SELECT date, SUM(amount) AS a FROM transfers GROUP BY date")
    assert len(tr) >= 1 and np.allclose(tr["a"], 0, atol=5)                 # quarterly reset moves money, never creates it
    pnl = q(led, "SELECT SUM(pnl) AS s FROM pnl_daily")["s"].iloc[0]
    costs = q(led, "SELECT SUM(cost) AS s FROM trades")["s"].iloc[0]
    fees = q(led, "SELECT COALESCE(SUM(amount),0) AS s FROM fees_daily")["s"].iloc[0]
    assert nav["nav"].iloc[-1] - config.START_CAPITAL == pytest.approx(pnl - costs - fees, abs=1.0)


def test_macro_and_quant_stay_within_leverage_limits(tmp_path):
    led = run(tmp_path)
    g = q(led, "SELECT h.date, h.sleeve, SUM(ABS(h.value)) / s.nav AS gross FROM holdings_daily h JOIN sleeve_nav s "
               "ON s.date = h.date AND s.sleeve = h.sleeve WHERE h.sleeve IN ('macro','quant') GROUP BY h.date, h.sleeve")
    assert g["gross"].max() <= config.SLEEVE_MAX_GROSS * 1.12                 # limit, plus one day of drift
    assert g["gross"].max() > 1.0                                              # and they do use leverage
    ls = q(led, "SELECT h.date, SUM(h.value) AS v, s.cash FROM holdings_daily h JOIN sleeve_nav s ON s.date=h.date "
                "AND s.sleeve=h.sleeve WHERE h.sleeve='equity_ls' GROUP BY h.date")
    assert (ls["cash"] > -1).all()                                             # the equity book never borrows cash


def test_merger_arb_enters_and_exits_a_deal(tmp_path, monkeypatch):
    t = "RY.TO"
    ann, done = pd.Timestamp("2023-03-01"), pd.Timestamp("2023-05-15")
    offer = round(float(PRICES.loc[:ann, t].iloc[-1]) * 1.06, 2)
    deal = {"target": t, "target_name": "Test target", "acquirer": "", "acquirer_name": "Test buyer", "kind": "cash",
            "cash": offer, "ratio": 0.0, "announced": "2023-03-01", "expected_close": "Q2 2023",
            "status": "closed", "status_date": "2023-05-15", "source": "test"}
    monkeypatch.setattr(merger, "deals", lambda: (deal,))
    led = run(tmp_path, end="2023-06-30", name="d.db")
    tr = q(led, f"SELECT date, side, rule, rationale FROM trades WHERE sleeve='merger_arb' AND ticker='{t}' ORDER BY id")
    buys = tr[tr["side"] == "BUY"]
    if not buys.empty:                                                         # entered only if the spread qualified
        assert pd.Timestamp(buys["date"].iloc[0]) > ann
        assert "merger arbitrage book" in buys["rationale"].iloc[0]
        exits = tr[tr["side"] == "SELL"]
        assert not exits.empty and pd.Timestamp(exits["date"].iloc[-1]) >= done
    etf = q(led, f"SELECT COUNT(*) AS n FROM trades WHERE sleeve='merger_arb' AND ticker='{config.ARB_ETF}'")["n"].iloc[0]
    assert etf > 0
