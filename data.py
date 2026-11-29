"""Price data: real Yahoo Finance adjusted closes (dividends included), with a
local cache as a fallback, or a synthetic demo dataset for offline testing."""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

import config
from universe import all_tickers

CACHE = os.path.join("data", "prices.csv.gz")


def tickers_needed() -> list[str]:
    return all_tickers() + [config.BENCHMARK] + list(config.EXTRA_BENCHMARKS)


def load_prices(start: str, end: str | None = None) -> pd.DataFrame:
    """Adjusted daily closes, one column per ticker.

    Downloads from Yahoo Finance. If the download fails or comes back empty, it
    falls back to the cached copy in data/prices.csv.gz (committed by the daily
    workflow), so one bad day at Yahoo never breaks the fund.
    """
    cached = _read_cache()
    try:
        import yfinance as yf  # imported here so --demo works without it

        raw = yf.download(tickers_needed(), start=start, end=end, auto_adjust=True,
                          progress=False, group_by="column", threads=True)
        closes = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw
        if closes is None or closes.dropna(how="all").empty:
            raise RuntimeError("empty download")
        fresh = _clean(closes)
    except Exception as e:  # noqa: BLE001
        if cached is None:
            raise RuntimeError(f"Yahoo Finance download failed ({e}) and no cache exists.") from e
        print(f"WARNING: Yahoo Finance download failed ({e}); using cached prices.", file=sys.stderr)
        return _slice(cached, start, end)

    merged = fresh if cached is None else fresh.combine_first(cached)
    _write_cache(merged)
    return _slice(_clean(merged), start, end)


def demo_prices(start: str = "2021-01-01", end: str = "2026-11-27", seed: int = 7) -> pd.DataFrame:
    """Random-walk prices with persistent drifts, so momentum has something to find."""
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range(start, end)
    stocks = all_tickers()
    n = len(dates)
    data = {}
    for t in stocks:
        vol = rng.uniform(0.15, 0.45) / np.sqrt(252)
        regimes = rng.normal(0.08, 0.20, size=n // 250 + 2) / 252   # trends persist ~1 year
        drift = np.repeat(regimes, 250)[:n]
        data[t] = 50 * np.exp(np.cumsum(rng.normal(drift, vol)))
    df = pd.DataFrame(data, index=dates)
    df[config.BENCHMARK] = df[stocks].mean(axis=1)
    for b in config.EXTRA_BENCHMARKS:
        df[b] = df[stocks].sample(n=20, axis=1, random_state=1).mean(axis=1)
    return _clean(df)


def _clean(df: pd.DataFrame) -> pd.DataFrame:
    df = df.sort_index()
    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
    df = df[~df.index.duplicated(keep="last")]
    df = df[df[config.BENCHMARK].notna()]          # keep only TSX trading days
    return df.ffill(limit=5)                         # bridge short data gaps


def _slice(df, start, end):
    df = df[df.index >= pd.Timestamp(start)]
    return df if end is None else df[df.index <= pd.Timestamp(end)]


def _read_cache() -> pd.DataFrame | None:
    if not os.path.exists(CACHE):
        return None
    return pd.read_csv(CACHE, index_col=0, parse_dates=True)


def _write_cache(df: pd.DataFrame) -> None:
    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    df.round(4).to_csv(CACHE, compression="gzip")
