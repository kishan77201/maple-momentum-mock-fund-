"""Event desk and outreach: choices are consistent, results are booked once, new money is not performance."""
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import desk  # noqa: E402
import events  # noqa: E402
import outreach  # noqa: E402
from data import demo_prices  # noqa: E402
from fund import run_fund_day  # noqa: E402
from ledger import Ledger  # noqa: E402
from rationale import template  # noqa: E402
from report import load_series  # noqa: E402

PRICES = demo_prices(end="2024-12-31")


@pytest.fixture
def fund(tmp_path, monkeypatch):
    monkeypatch.setattr(desk, "DIR", str(tmp_path / "desk"))
    db = str(tmp_path / "beta.db")
    monkeypatch.setattr(desk, "active", lambda: ("beta", db))
    led = Ledger(db)
    days = PRICES.index[(PRICES.index >= "2023-02-01") & (PRICES.index <= "2023-04-28")]
    for d in days[:20]:
        run_fund_day(led, PRICES, d, template, desk_phase="beta")
    return led, db, days


def test_choices_span_both_paths_and_decide_is_reproducible(fund, monkeypatch):
    led, db, days = fund
    monkeypatch.setattr(desk, "today", lambda: days[19])
    ev = desk.start_event(kind="geopolitical", severity="severe")
    assert [c["key"] for c in ev["choices"]] == ["A", "B", "C", "D"]
    for c in ev["choices"]:
        assert c["worst"] <= c["best"] and c["benefit"] and c["flaw"]
    a = {c["key"]: c for c in ev["choices"]}
    # leaning in moves further than holding in both directions; cutting risk moves less (before costs)
    swing = lambda k: a[k]["if_continues"] - a[k]["if_rebounds"]
    assert abs(swing("D")) > abs(swing("A")) > abs(swing("B"))
    d1 = events.decide(dict(ev), "A")
    d2 = events.decide(dict(ev), "D")
    assert d1["path"] == d2["path"]                       # the market does not care what the fund chose


def test_event_is_booked_once_as_simulated_pnl(fund, monkeypatch):
    led, db, days = fund
    monkeypatch.setattr(desk, "today", lambda: days[19])
    ev = desk.start_event(kind="tariff_escalation", severity="moderate")
    ev = desk.choose(ev["id"], "A")
    for d in days[20:25]:
        run_fund_day(led, PRICES, d, template, desk_phase="beta")
    booked = pd.read_sql("SELECT SUM(pnl) AS s, COUNT(DISTINCT date) AS n FROM pnl_daily WHERE book='Event'", led.db)
    assert booked["n"].iloc[0] == 1
    assert booked["s"].iloc[0] == pytest.approx(ev["result"], abs=0.05)


def test_new_money_arrives_on_funding_day_and_is_not_performance(fund, monkeypatch):
    led, db, days = fund
    monkeypatch.setattr(desk, "today", lambda: days[19])
    pi = desk.hold_pitch()
    pi.update({"status": "committed", "amount": 200_000, "funding_date": days[22].strftime("%Y-%m-%d")})
    desk._save(desk._path("pitches", f"{pi['id']}.json"), pi)
    for d in days[20:30]:
        run_fund_day(led, PRICES, d, template, desk_phase="beta")
    s = load_series(led.db)
    day = days[22]
    assert s.loc[day, "aum"] - s.loc[days[21], "aum"] > 150_000                       # the money arrived
    assert abs(s.loc[day, "nav"] / s.loc[days[21], "nav"] - 1) < 0.03                 # but not as a 40% gain
    # every dollar still reconciles: P&L - costs - fees + subscriptions
    nav = pd.read_sql("SELECT nav FROM nav ORDER BY date", led.db)["nav"]
    pnl = pd.read_sql("SELECT SUM(pnl) AS s FROM pnl_daily", led.db)["s"].iloc[0]
    costs = pd.read_sql("SELECT SUM(cost) AS s FROM trades", led.db)["s"].iloc[0]
    fees = pd.read_sql("SELECT COALESCE(SUM(amount),0) AS s FROM fees_daily", led.db)["s"].iloc[0]
    assert nav.iloc[-1] - config.START_CAPITAL == pytest.approx(pnl - costs - fees + 200_000, abs=1.0)


def test_pitch_outcomes_follow_the_score():
    p = outreach.new_prospect("t-1", set())
    assert p["fictional"]
    assert outreach.decide(p, 0.30, 5e7)["amount"] == 0
    assert outreach.decide(p, 0.78, 5e7)["amount"] == p["ask"]
    assert outreach.decide(p, 0.90, 5e7)["amount"] > p["ask"]
    assert outreach.decide(p, 0.90, 1e5)["amount"] <= 0.4 * 1e5 / 0.6 + 1      # no investor above 40% of the fund
    pension = {**p, "type": "pension", "min_track_months": outreach.MIN_TRACK["pension"]}
    assert outreach.decide(pension, 0.99, 5e7, months=6)["outcome"] == "introduction only"   # 3-year minimum
    assert outreach.decide(pension, 0.99, 5e7, months=40)["amount"] > 0


def test_real_crisis_replay_uses_real_prices_and_reveals_after_the_choice(fund, monkeypatch):
    import replay
    led, db, days = fund
    monkeypatch.setattr(desk, "today", lambda: days[19])
    px = PRICES.copy()
    # stand-in history covering one replay episode window, built from the demo prices shifted back in time
    hist = px.copy()
    hist.index = hist.index - (hist.index[-1] - pd.Timestamp("2025-05-30"))
    snap = desk.snapshot(db)
    ev = events.new_replay("r-1", snap["holdings"], snap["nav"], hist, which=len(replay.EPISODES) - 1)
    assert ev["kind"] == "replay" and "revealed" not in ev and len(ev["choices"]) == 4
    done = events.decide(dict(ev), "A", px=hist)
    assert done["revealed"] == replay.EPISODES[-1]["name"]
    assert set(done["all_results"]) == {"A", "B", "C", "D"}
    assert done["result"] == done["all_results"]["A"]


def test_stress_tests_and_var_from_positions():
    import replay
    hold = [{"ticker": "SPY", "value": 100_000.0, "sleeve": "macro"}, {"ticker": "TLT", "value": -50_000.0, "sleeve": "quant"}]
    g = np.random.default_rng(1)
    px = pd.DataFrame({"SPY": np.linspace(100, 110, 300) * np.exp(g.normal(0, 0.01, 300)),
                       "TLT": np.linspace(100, 90, 300) * np.exp(g.normal(0, 0.008, 300)),
                       config.BENCHMARK: 100.0, config.ARB_ETF: 30.0},
                      index=pd.bdate_range("2024-06-03", periods=300))
    v = replay.value_at_risk(hold, 1e6, px)
    assert v["var95"] > 0 and v["es95"] >= v["var95"]
    px = px.assign(SPY=np.linspace(100, 110, 300), TLT=np.linspace(100, 90, 300))
    r = replay.window_returns(px, "2024-07-01", "2024-08-01")
    p = replay.pnl_by_sleeve(hold, r)
    assert p["macro"] > 0 and p["quant"] > 0                     # stocks up, bonds down: both legs gain


def test_fees_and_expenses_are_charged(fund, monkeypatch):
    import json
    led, db, days = fund
    led.set("investors", json.dumps([{"party": "Test LP", "amount": 100_000, "idx0": 1.0, "hwm": 1.0,
                                       "mgmt": 0.02, "perf": 0.2, "since": "2023-01-01"}]))
    for d in days[20:25]:
        run_fund_day(led, PRICES, d, template, desk_phase="beta")
    f = pd.read_sql("SELECT kind, SUM(amount) AS a FROM fees_daily GROUP BY kind", led.db).set_index("kind")["a"]
    assert f["expenses"] > 0 and f["mgmt_fee"] > 0
    assert f["expenses"] == pytest.approx(500_000 * config.OPEX_RATE / 252 * 24, rel=0.15)
