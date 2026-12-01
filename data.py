"""Price data: real Yahoo Finance adjusted opens and closes (dividends included),
with a local cache as a fallback, or a synthetic demo dataset for offline testing.

Trades fill at the market open; positions are marked at the close."""
from __future__ import annotations

import os
import sys

import numpy as np
import pandas as pd

import config
from universe import all_tickers

CACHE = os.path.join("data", "prices.csv.gz")
OPEN_CACHE = os.path.join("data", "opens.csv.gz")
HLV_CACHE = {k: os.path.join("data", f"{k}.csv.gz") for k in ("highs", "lows", "volumes")}


def tickers_needed() -> list[str]:
    import macro
    import merger
    t = all_tickers() + [config.BENCHMARK] + list(config.EXTRA_BENCHMARKS) + macro.tickers() + merger.tickers()
    return list(dict.fromkeys(t))


RATES_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "canada_rates.csv")


def add_canada_rate(df: pd.DataFrame) -> pd.DataFrame:
    """Add CA_RATE: the Bank of Canada policy rate (%) in force on each date (the fund's cash rate)."""
    if df is None or df.empty:
        return df
    r = pd.read_csv(RATES_FILE, comment="#", parse_dates=["date"]).set_index("date")["rate"]
    df = df.copy()
    df["CA_RATE"] = r.reindex(df.index.union(r.index)).ffill().reindex(df.index)
    return df


def load_prices(start: str, end: str | None = None) -> pd.DataFrame:
    """Adjusted daily closes, one column per ticker."""
    return load_bars(start, end)[0]


def toronto_today() -> pd.Timestamp:
    return pd.Timestamp.now(tz="America/Toronto").tz_localize(None).normalize()


def load_bars(start: str, end: str | None = None, intraday: bool = False):
    """(closes, opens): adjusted daily closes and opens, one column per ticker.

    Downloads from Yahoo Finance. If the download fails or comes back empty, it
    falls back to the cached copies in data/ (committed by the daily workflow),
    so one bad day at Yahoo never breaks the fund.

    intraday=True is for the morning run: today's "close" is only the latest
    price while the market is open, so it is dropped (and never cached); today's
    open is kept, because that is the price the morning trades fill at.
    """
    cached, cached_o = _read_cache(CACHE), _read_cache(OPEN_CACHE)
    try:
        import yfinance as yf  # imported here so --demo works without it

        raw = yf.download(tickers_needed(), start=start, end=end, auto_adjust=True,
                          progress=False, group_by="column", threads=True)
        closes = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw
        if closes is None or closes.dropna(how="all").empty:
            raise RuntimeError("empty download")
        opens = raw["Open"] if isinstance(raw.columns, pd.MultiIndex) else None
        fresh = _clean(closes)
        fresh_o = _clean(opens, fill=False) if opens is not None else None
        hlv = {}
        if isinstance(raw.columns, pd.MultiIndex):
            for k, col in (("highs", "High"), ("lows", "Low"), ("volumes", "Volume")):
                if col in raw.columns.get_level_values(0):
                    hlv[k] = _clean(raw[col], fill=False)
    except Exception as e:  # noqa: BLE001
        if cached is None:
            raise RuntimeError(f"Yahoo Finance download failed ({e}) and no cache exists.") from e
        print(f"WARNING: Yahoo Finance download failed ({e}); using cached prices.", file=sys.stderr)
        closes_c = add_canada_rate(_slice(cached, start, end))
        _set_costs(closes_c, {k: _read_cache(p) for k, p in HLV_CACHE.items()}, intraday)
        return closes_c, (None if cached_o is None else _slice(cached_o, start, end))

    if intraday:
        fresh = fresh[fresh.index < toronto_today()]
    merged = fresh if cached is None else fresh.combine_first(cached)
    _write_cache(merged, CACHE)
    merged_o = None
    if fresh_o is not None:
        merged_o = fresh_o if cached_o is None else fresh_o.combine_first(cached_o)
        _write_cache(merged_o, OPEN_CACHE)
        merged_o = _slice(_clean(merged_o, fill=False), start, end)
    for k, f in hlv.items():                             # highs, lows and volumes: for the cost model
        if intraday:
            f = f[f.index < toronto_today()]
        c = _read_cache(HLV_CACHE[k])
        f = f if c is None else f.combine_first(c)
        _write_cache(f, HLV_CACHE[k])
        hlv[k] = f
    closes_out = add_canada_rate(_slice(_clean(merged), start, end))
    _set_costs(closes_out, hlv, intraday)
    return closes_out, merged_o


def _set_costs(closes, hlv, intraday=False):
    """Hand highs, lows and volumes to the cost model (costs.py)."""
    import costs
    costs.set_market_data(closes, hlv.get("highs"), hlv.get("lows"), hlv.get("volumes"))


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
    # macro ETFs, signal series and the merger-arbitrage ETF (separate random stream, so the
    # stock prices above stay identical whatever is added here)
    import macro
    r2 = np.random.default_rng(seed + 1000)
    vols = {"Equity index": 0.16, "Government bonds": 0.07, "Gold": 0.15, "Commodities": 0.18, "Currencies": 0.07}
    extra = {t: vols.get(macro.asset_class(t), 0.10) for t in macro.ASSETS if t not in df}
    extra.update({"HYG": 0.08, "TIP": 0.06, "CPER": 0.22, config.ARB_ETF: 0.05})
    for t, v in extra.items():
        regimes = r2.normal(0.03, 0.10, size=n // 120 + 2) / 252
        df[t] = 40 * np.exp(np.cumsum(r2.normal(np.repeat(regimes, 120)[:n], v / np.sqrt(252))))
    df["^TNX"] = 3.5 + np.cumsum(r2.normal(0, 0.04, n)).clip(-2.5, 2.5)
    df["^IRX"] = (3.0 + np.cumsum(r2.normal(0, 0.03, n))).clip(0.05, 6)
    df = add_canada_rate(_clean(df))
    # synthetic highs, lows and volumes for the cost model (separate stream again)
    r3 = np.random.default_rng(seed + 2000)
    traded = [c for c in df.columns if not c.startswith("^") and c != "CA_RATE"]
    rng_hl = pd.DataFrame(np.abs(r3.normal(0, 0.008, (n, len(traded)))), index=df.index, columns=traded)
    vols = pd.DataFrame(r3.uniform(3e5, 5e6, (1, len(traded))).repeat(n, 0), index=df.index, columns=traded)
    _set_costs(df, {"highs": df[traded] * (1 + rng_hl), "lows": df[traded] * (1 - rng_hl), "volumes": vols})
    return df


def _clean(df: pd.DataFrame, fill: bool = True) -> pd.DataFrame:
    df = df.sort_index()
    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
    df = df[~df.index.duplicated(keep="last")]
    df = df[df[config.BENCHMARK].notna()]          # keep only TSX trading days
    return df.ffill(limit=5) if fill else df         # bridge short gaps in closes (never in opens)


def _slice(df, start, end):
    df = df[df.index >= pd.Timestamp(start)]
    return df if end is None else df[df.index <= pd.Timestamp(end)]


def _read_cache(path: str = CACHE) -> pd.DataFrame | None:
    if not os.path.exists(path):
        return None
    return pd.read_csv(path, index_col=0, parse_dates=True)


def _write_cache(df: pd.DataFrame, path: str = CACHE) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    df.round(4).to_csv(path, compression="gzip")
