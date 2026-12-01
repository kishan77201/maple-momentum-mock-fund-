"""Per-order trading costs and per-stock borrow fees (cost model "liquidity").

A real order pays three things, and this module charges each one separately:

1. Half the bid-ask spread. Estimated per stock from daily highs, lows and
   closes (Abdi & Ranaldo, 2017, "A Simple Estimation of Bid-Ask Spreads from
   Daily Close, High, and Low Prices"), averaged over the last 21 days.
2. Market impact. A large order moves the price against itself. The standard
   square-root law: impact = 0.7 x daily volatility x sqrt(order value /
   average daily traded value). Small for TSX 60 banks, larger for thin ETFs.
3. Broker commissions: Interactive Brokers' fixed per-share rates, with their
   minimum and maximum per order.

Shorts pay each stock's own annual borrow fee and can only short as many shares
as lenders make available, both from Interactive Brokers' public short-stock
file (fetched daily by `run.py borrow` into data/borrow.csv).

Every estimate uses only data from before the trading day, so a backtest never
sees the future. Missing data falls back to the flat rates in config.py.
"""
from __future__ import annotations

import math
import os
import re

import numpy as np
import pandas as pd

import config

_MD: dict[str, pd.DataFrame] = {}
_BORROW: dict = {"mtime": None, "df": None}


# ---------------------------------------------------------------- market data
def set_market_data(closes: pd.DataFrame | None, highs: pd.DataFrame | None,
                    lows: pd.DataFrame | None, volumes: pd.DataFrame | None) -> None:
    """Precompute spread, traded-value and volatility estimates (each shifted so day d sees only data before d)."""
    _MD.clear()
    if closes is None or highs is None or lows is None:
        return
    cols = [c for c in closes.columns if c in highs.columns and c in lows.columns]
    if not cols:
        return
    idx = closes.index
    c = np.log(closes[cols].astype(float))
    h = np.log(highs.reindex(index=idx, columns=cols).astype(float))
    lo = np.log(lows.reindex(index=idx, columns=cols).astype(float))
    eta = (h + lo) / 2
    s2 = 4 * (c - eta) * (c - eta.shift(-1))              # uses day t+1's high/low...
    spread = np.sqrt(s2.rolling(config.SPREAD_LOOKBACK, min_periods=10).mean().clip(lower=0))
    _MD["spread"] = spread.shift(2)                       # ...so day d uses estimates ending at d-2
    sigma = c.diff().rolling(config.ADV_LOOKBACK, min_periods=10).std()
    _MD["sigma"] = sigma.shift(1)
    if volumes is not None:
        v = volumes.reindex(index=idx, columns=cols).astype(float)
        dv = (closes[cols] * v).replace(0, np.nan)
        _MD["adv"] = dv.rolling(config.ADV_LOOKBACK, min_periods=5).mean().shift(1)


def has_market_data() -> bool:
    return "spread" in _MD


def active(d) -> bool:
    """True when the liquidity cost model applies to trading day d."""
    return config.COST_MODEL == "liquidity" and pd.Timestamp(d) >= pd.Timestamp(config.COST_MODEL_START)


def _at(frame_name: str, ticker: str, d) -> float | None:
    f = _MD.get(frame_name)
    if f is None or ticker not in f.columns:
        return None
    d = pd.Timestamp(d)
    if d < f.index[0]:
        return None
    v = f[ticker].asof(d)                                 # last non-missing value on or before d
    return float(v) if pd.notna(v) and math.isfinite(float(v)) else None


def currency(ticker: str) -> str:
    return "CAD" if ticker.endswith(".TO") else "USD"


def commission(ticker: str, shares: int, value: float) -> float:
    rate, minimum, cap = config.COMMISSION[currency(ticker)]
    c = max(abs(shares) * rate, minimum)
    return round(min(c, cap * abs(value)), 2)


def order_cost(ticker: str, shares: int, px: float, d, flat_bps: float) -> tuple[float, dict]:
    """(cost in C$, breakdown) for an order of `shares` at `px` on day d."""
    value = abs(shares) * px
    if not active(d):
        return value * flat_bps / 1e4, {"cost_model": "flat", "cost_bps": flat_bps}
    spread = _at("spread", ticker, d)
    half = (config.MIN_HALF_SPREAD_BPS if spread is None
            else min(max(spread / 2 * 1e4, config.MIN_HALF_SPREAD_BPS), config.MAX_HALF_SPREAD_BPS))
    sigma, adv = _at("sigma", ticker, d), _at("adv", ticker, d)
    impact = (config.IMPACT_COEF * sigma * math.sqrt(value / adv) * 1e4) if (sigma and adv) else 0.0
    if spread is None and not adv:                       # no market data at all: the flat rate
        half, impact = flat_bps, 0.0
    bps = min(half + impact, config.MAX_ORDER_COST_BPS)
    comm = commission(ticker, shares, value)
    cost = value * bps / 1e4 + comm
    return cost, {"cost_model": "liquidity", "half_spread_bps": round(half, 2),
                  "impact_bps": round(impact, 2), "commission": comm,
                  "cost_bps": round(cost / value * 1e4, 2) if value else 0.0,
                  "adv_share": round(value / adv, 4) if adv else None}


def max_shares(ticker: str, px: float, d) -> int | None:
    """Largest order the volume rule allows (MAX_ADV_SHARE of average daily traded value), or None if unknown."""
    if not active(d):
        return None
    adv = _at("adv", ticker, d)
    if not adv or px <= 0:
        return None
    return max(int(config.MAX_ADV_SHARE * adv / px), 1)


# ---------------------------------------------------------------- borrow
def _borrow_table() -> pd.DataFrame | None:
    path = config.BORROW_FILE
    if not os.path.exists(path):
        return None
    m = os.path.getmtime(path)
    if _BORROW["mtime"] != m:
        df = pd.read_csv(path, parse_dates=["date"])
        _BORROW.update(mtime=m, df=df if not df.empty else None)
    return _BORROW["df"]


def _borrow_row(ticker: str, d):
    df = _borrow_table()
    if df is None:
        return None
    d = pd.Timestamp(d)
    rows = df[(df["ticker"] == ticker) & (df["date"] < d)
              & (df["date"] >= d - pd.Timedelta(days=config.BORROW_MAX_AGE_DAYS))]
    return None if rows.empty else rows.sort_values("date").iloc[-1]


def borrow_rate(ticker: str, d) -> float:
    """Annual borrow fee (decimal) for shorting `ticker` on day d."""
    if not active(d):
        return config.BORROW_COST
    r = _borrow_row(ticker, d)
    if r is None or pd.isna(r["fee_rate"]):
        return config.BORROW_COST
    return float(r["fee_rate"]) / 100


def borrow_available(ticker: str, d) -> int | None:
    """Shares lenders make available to short, or None if unknown."""
    if not active(d):
        return None
    r = _borrow_row(ticker, d)
    if r is None or pd.isna(r["available"]):
        return None
    return int(r["available"])


# ---------------------------------------------------------------- IBKR short-stock file
def ib_symbol(ticker: str) -> str:
    """Yahoo ticker -> Interactive Brokers symbol (RY.TO -> RY, GIB-A.TO -> GIB.A, BIP-UN.TO -> BIP.UN)."""
    return ticker[:-3].replace("-", ".") if ticker.endswith(".TO") else ticker.replace("-", ".")


def parse_short_file(text: str) -> pd.DataFrame:
    """Parse one IBKR short-stock file (pipe-separated, header line starting '#SYM')."""
    header, rows = None, []
    for line in text.splitlines():
        if line.startswith("#SYM"):
            header = [h.strip("#").strip().upper() for h in line.split("|")]
            continue
        if line.startswith("#") or not line.strip() or header is None:
            continue
        parts = line.split("|")
        rows.append(dict(zip(header, parts)))
    df = pd.DataFrame(rows)
    if df.empty:
        return pd.DataFrame(columns=["symbol", "fee_rate", "available"])

    def num(x):
        x = str(x).strip()
        m = re.search(r"[\d.]+", x)
        return float(m.group()) if m else np.nan
    return pd.DataFrame({"symbol": df["SYM"].str.strip(),
                         "fee_rate": df.get("FEERATE", pd.Series(dtype=str)).map(num),
                         "available": df.get("AVAILABLE", pd.Series(dtype=str)).map(num)})


def borrow_snapshot(files: dict[str, str], tickers: list[str], date: str) -> pd.DataFrame:
    """Rows (date, ticker, fee_rate %, available shares) for the fund's tickers from {country: file text}."""
    out = []
    tables = {k: parse_short_file(v).drop_duplicates("symbol").set_index("symbol") for k, v in files.items()}
    for t in tickers:
        tab = tables.get("canada" if t.endswith(".TO") else "usa")
        if tab is None:
            continue
        s = ib_symbol(t)
        if s in tab.index:
            r = tab.loc[s]
            out.append({"date": date, "ticker": t, "fee_rate": r["fee_rate"], "available": r["available"]})
    return pd.DataFrame(out, columns=["date", "ticker", "fee_rate", "available"])


def fetch_borrow(tickers: list[str], date: str, path: str | None = None) -> int:
    """Download today's IBKR short-stock files (anonymous FTP) and append the fund's tickers to data/borrow.csv."""
    import ftplib
    import io
    path = path or config.BORROW_FILE
    files = {}
    with ftplib.FTP("ftp2.interactivebrokers.com", timeout=60) as ftp:
        ftp.login("shortstock", "")
        for name in ("canada", "usa"):
            buf = io.BytesIO()
            ftp.retrbinary(f"RETR {name}.txt", buf.write)
            files[name] = buf.getvalue().decode("utf-8", "replace")
    snap = borrow_snapshot(files, tickers, date)
    old = pd.read_csv(path) if os.path.exists(path) else pd.DataFrame(columns=snap.columns)
    old = old[old["date"] != date]
    allrows = pd.concat([old, snap], ignore_index=True)
    keep = pd.to_datetime(allrows["date"]) >= pd.Timestamp(date) - pd.Timedelta(days=400)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    allrows[keep].to_csv(path, index=False)
    return len(snap)
