"""Run with:  python -m pytest -q
Uses synthetic demo prices, so it needs no internet."""
import json
import os
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import universe  # noqa: E402
from data import demo_prices  # noqa: E402
from engine import run_day  # noqa: E402
from ledger import Ledger  # noqa: E402
from rationale import template  # noqa: E402
from strategy import select, select_shorts  # noqa: E402

PRICES = demo_prices(end="2024-12-31")


def explain(f):
    return template(f)


def backtest(tmp_path, start="2023-01-02", end="2024-06-28", **overrides):
    saved = {k: getattr(config, k) for k in overrides}
    for k, v in overrides.items():
        setattr(config, k, v)
    try:
        ledger = Ledger(str(tmp_path / "t.db"))
        for d in PRICES.index[(PRICES.index >= start) & (PRICES.index <= end)]:
            run_day(ledger, PRICES, d, explain)
        return ledger
    finally:
        for k, v in saved.items():
            setattr(config, k, v)


def q(ledger, sql):
    return pd.read_sql(sql, ledger.db)


# ---------------------------------------------------------------- accounting
def test_nav_identity_and_no_negative_cash(tmp_path):
    led = backtest(tmp_path)
    nav = q(led, "SELECT * FROM nav")
    assert (nav["cash"] >= -0.01).all()
    assert np.allclose(nav["cash"] + nav["invested"], nav["nav"])
    assert nav["nav"].iloc[0] == pytest.approx(config.START_CAPITAL, rel=0.01)


def test_every_trade_has_a_rationale(tmp_path):
    tr = q(backtest(tmp_path), "SELECT rationale FROM trades")
    assert len(tr) > 0 and tr["rationale"].str.len().min() > 20


# ---------------------------------------------------------------- limits
def test_position_counts_and_sector_caps(tmp_path):
    led = backtest(tmp_path)
    h = q(led, "SELECT * FROM holdings_daily")
    stocks = h[h["ticker"] != config.BENCHMARK]
    assert stocks[stocks["shares"] > 0].groupby("date")["ticker"].count().max() <= config.N_HOLDINGS
    assert stocks[stocks["shares"] < 0].groupby("date")["ticker"].count().max() <= config.N_SHORTS
    rebal = q(led, "SELECT DISTINCT date FROM trades WHERE rule IN ('new_long','exit_long','new_short')")["date"]
    r = stocks[stocks["date"].isin(rebal)]
    longs = r[r["weight"] > 0].groupby(["date", "sector"])["weight"].sum()
    shorts = -r[r["weight"] < 0].groupby(["date", "sector"])["weight"].sum()
    assert longs.max() <= config.SECTOR_CAP + 4 * config.TRADE_THRESHOLD
    assert shorts.max() <= config.SHORT_SECTOR_CAP + 6 * config.TRADE_THRESHOLD


def test_shorts_only_open_on_downtrends_and_never_overlap_longs(tmp_path):
    led = backtest(tmp_path)
    tr = q(led, "SELECT facts FROM trades WHERE rule='new_short'")
    assert len(tr) > 0
    assert all(json.loads(f)["above_200d_ma"] is False for f in tr["facts"])
    h = q(led, "SELECT date, ticker, shares FROM holdings_daily")
    assert h.groupby(["date", "ticker"]).size().max() == 1          # one signed position per name


def test_net_exposure_within_limit_after_rebalance(tmp_path):
    led = backtest(tmp_path, NET_MAX=0.10)
    h = q(led, "SELECT * FROM holdings_daily")
    nav = q(led, "SELECT date, nav FROM nav").set_index("date")["nav"]
    rebal = q(led, "SELECT DISTINCT date FROM trades WHERE rule IN ('new_long','new_short','hedge')")["date"]
    net = h[h["date"].isin(rebal)].groupby("date")["value"].sum() / nav
    assert net.dropna().max() <= 0.10 + 0.06                         # whole-share rounding and resize tolerance


def test_borrow_fees_and_short_squeeze_stop(tmp_path):
    led = backtest(tmp_path, SHORT_STOP=0.05)
    assert q(led, "SELECT SUM(amount) a FROM fees_daily WHERE kind='borrow'")["a"][0] > 0
    stops = q(led, "SELECT side FROM trades WHERE rule='short_stop'")
    assert len(stops) > 0 and set(stops["side"]) == {"COVER"}


def test_long_only_mode_has_no_shorts(tmp_path):
    led = backtest(tmp_path, STRATEGY="long_only", USE_VOL_TARGET=False)
    assert (q(led, "SELECT shares FROM holdings_daily")["shares"] > 0).all()


def test_stop_switch_off_means_no_stop_trades(tmp_path):
    led = backtest(tmp_path, USE_TRAILING_STOP=False)
    assert q(led, "SELECT COUNT(*) n FROM trades WHERE rule='trailing_stop'")["n"][0] == 0


def test_vol_target_never_levers_up(tmp_path):
    led = backtest(tmp_path, USE_VOL_TARGET=True, TARGET_VOL=0.02)
    h = q(led, "SELECT * FROM holdings_daily")
    nav = q(led, "SELECT date, nav FROM nav").set_index("date")["nav"]
    gross = h.assign(a=h["value"].abs()).groupby("date")["a"].sum() / nav
    assert gross.dropna().max() <= config.INVESTED_FRACTION + config.SHORT_BOOK + 0.1
    assert float(led.get("exposure_scale")) < 1.0                    # a 2% target must scale the book down


# ---------------------------------------------------------------- no look-ahead
def test_decisions_ignore_todays_prices(tmp_path):
    """Shock every stock's price ON the rebalance day: the stocks chosen must not change."""
    day = PRICES.index[PRICES.index >= "2024-03-01"][0]
    shocked = PRICES.copy()
    rng = np.random.default_rng(0)
    stocks = universe.all_tickers()
    shocked.loc[day, stocks] = shocked.loc[day, stocks] * rng.uniform(0.5, 1.5, len(stocks))
    picks = []
    for i, px in enumerate([PRICES, shocked]):
        led = Ledger(str(tmp_path / f"la{i}.db"))
        run_day(led, px, day, explain)
        picks.append(set(q(led, "SELECT ticker || side AS k FROM trades")["k"]))
    assert picks[0] == picks[1]


# ---------------------------------------------------------------- buffer
def _scores(n=30):
    df = pd.DataFrame({
        "sector": [f"S{i % 10}" for i in range(n)],   # 10 sectors, so the cap never binds here
        "uptrend": True, "rank": range(1, n + 1), "elig_rank": range(1, n + 1),
    }, index=[f"T{i}" for i in range(1, n + 1)])
    return df


def test_buffer_keeps_holding_inside_22_and_drops_outside():
    s = _scores()
    sel, reasons = select(s, held={"T20", "T23"})
    assert "T20" in sel                       # rank 20 <= buffer 22: kept
    assert "T23" not in sel and "sell buffer" in reasons["T23"]
    assert "T16" not in sel                   # new names only fill open slots from the top


def test_without_buffer_rank_16_holding_is_sold(monkeypatch):
    monkeypatch.setattr(config, "BUFFER_RANK", config.N_HOLDINGS)
    sel, _ = select(_scores(), held={"T16"})
    assert "T16" not in sel


def test_trend_filter_excludes_downtrends():
    s = _scores()
    s.loc["T1", "uptrend"] = False
    s.loc["T1", "elig_rank"] = np.nan
    sel, reasons = select(s)
    assert "T1" not in sel and "200-day" in reasons["T1"]


# ---------------------------------------------------------------- point-in-time universe
def test_members_on_respects_dates(tmp_path, monkeypatch):
    f = tmp_path / "uh.csv"
    f.write_text("ticker,sector,start_date,end_date\nAAA.TO,Energy,,2020-01-01\nBBB.TO,Energy,2020-01-01,\n")
    monkeypatch.setattr(universe, "HISTORY_FILE", str(f))
    universe._history.cache_clear()
    try:
        assert set(universe.members_on("2019-06-01")) == {"AAA.TO"}
        assert set(universe.members_on("2021-06-01")) == {"BBB.TO"}
    finally:
        universe._history.cache_clear()


def test_short_selection_buffer_and_trend():
    s = _scores()
    s["uptrend"] = False
    s["elig_rank"] = np.nan
    s["short_rank"] = range(1, len(s) + 1)
    sel, reasons = select_shorts(s, held={"T20", "T25"})
    assert "T20" in sel                                       # short rank 20 <= cover buffer 21: kept
    assert "T25" not in sel and "cover buffer" in reasons["T25"]
    assert len(sel) == config.N_SHORTS
    s.loc["T20", "uptrend"] = True
    sel, reasons = select_shorts(s, held={"T20"})
    assert "T20" not in sel and "200-day" in reasons["T20"]


def _opens():
    rng = np.random.default_rng(3)
    prev = PRICES.shift(1).bfill()
    return prev * (1 + rng.normal(0, 0.004, PRICES.shape))          # opens gap a little from the prior close


def test_fills_at_open_and_morning_plus_evening_equals_full_day(tmp_path):
    opens = _opens()
    days = PRICES.index[(PRICES.index >= "2023-01-02") & (PRICES.index <= "2023-03-31")]
    full = Ledger(str(tmp_path / "full.db"))
    split = Ledger(str(tmp_path / "split.db"))
    for d in days:
        run_day(full, PRICES, d, explain, opens)
        morning = run_day(split, PRICES.loc[PRICES.index < d], d, explain, opens, stage="open")
        run_day(split, PRICES, d, explain, opens, stage="close")
        assert morning["nav"] is not None
    a, b = q(full, "SELECT * FROM nav ORDER BY date"), q(split, "SELECT * FROM nav ORDER BY date")
    assert len(a) == len(b) == len(days)
    assert np.allclose(a["nav"], b["nav"])
    tr = q(split, "SELECT date, ticker, price FROM trades")
    assert len(tr) > 0
    for _, t in tr.iterrows():                                       # every fill is today's opening price
        assert t["price"] == pytest.approx(opens.loc[t["date"], t["ticker"]])
    # P&L by position + trading costs + borrow fees explains every dollar of NAV change
    pnl = q(split, "SELECT SUM(pnl) AS s FROM pnl_daily")["s"].iloc[0]
    costs = q(split, "SELECT SUM(cost) AS s FROM trades")["s"].iloc[0]
    fees = q(split, "SELECT COALESCE(SUM(amount),0) AS s FROM fees_daily")["s"].iloc[0]
    assert b["nav"].iloc[-1] - config.START_CAPITAL == pytest.approx(pnl - costs - fees, abs=0.05)
    assert q(split, "SELECT COUNT(*) AS n FROM holdings_daily WHERE date=?".replace("?", f"'{days[-1].date()}'"))["n"].iloc[0] > 0
    facts = json.loads(q(split, "SELECT facts FROM trades LIMIT 1")["facts"].iloc[0])
    assert facts["filled_at"] == "market open"
