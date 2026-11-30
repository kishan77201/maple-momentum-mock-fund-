"""Signals and selection. Pure functions: price history in, ranked list out.

`hist` must only contain closes up to the PREVIOUS trading day (no look-ahead).
"""
from __future__ import annotations

import numpy as np
import pandas as pd

import config
from universe import UNIVERSE, sector_of


def score_universe(hist: pd.DataFrame, members: dict[str, str] | None = None) -> pd.DataFrame:
    """Score every index member (point-in-time if `members` is given)."""
    rows = []
    for tkr in (members if members is not None else UNIVERSE):
        if tkr not in hist:
            continue
        s = hist[tkr].dropna()
        if len(s) < config.MIN_HISTORY:
            continue
        last = s.iloc[-1]
        momentum = s.iloc[-1 - config.MOM_SKIP] / s.iloc[-1 - config.MOM_LOOKBACK] - 1
        vol = s.pct_change().iloc[-config.VOL_LOOKBACK:].std() * np.sqrt(252)
        ma = s.iloc[-config.TREND_MA:].mean()
        rows.append({
            "ticker": tkr,
            "sector": members[tkr] if members else sector_of(tkr),
            "momentum": momentum,
            "volatility": vol,
            "score": momentum / vol if vol > 0 else np.nan,
            "last_close": last,
            "ma200": ma,
            "uptrend": bool(last > ma),
        })
    df = pd.DataFrame(rows).dropna(subset=["score"])
    if df.empty:
        return df
    df = df.sort_values("score", ascending=False).reset_index(drop=True)
    df["rank"] = np.arange(1, len(df) + 1)
    df = df.set_index("ticker")
    # rank among stocks that pass the trend filter (what the buy/sell buffer uses)
    df["elig_rank"] = np.nan
    up = df.index[df["uptrend"]]
    df.loc[up, "elig_rank"] = np.arange(1, len(up) + 1)
    # rank among short candidates (below the 200-day average), weakest = 1
    df["short_rank"] = np.nan
    down = df.index[~df["uptrend"]][::-1]
    df.loc[down, "short_rank"] = np.arange(1, len(down) + 1)
    return df


def select(scores: pd.DataFrame, held=()) -> tuple[list[str], dict[str, str]]:
    """Top-N eligible names with a buy/sell buffer and a sector cap.

    1. Current holdings stay if they still pass the trend filter and rank within
       the top BUFFER_RANK eligible stocks (sector cap permitting).
    2. Empty slots are filled with the best-ranked new names, skipping any that
       would breach the sector cap.

    Returns (selected tickers, {ticker: reason it was NOT selected}).
    """
    held = set(held)
    tw = config.target_weight()
    eligible = scores[scores["uptrend"]]
    selected, reasons, sector_w = [], {}, {}

    def try_add(tkr, row) -> bool:
        sec = row["sector"]
        if sector_w.get(sec, 0.0) + tw > config.SECTOR_CAP + 1e-9:
            reasons[tkr] = f"{sec} was already at the {config.SECTOR_CAP:.0%} sector cap"
            return False
        selected.append(tkr)
        sector_w[sec] = sector_w.get(sec, 0.0) + tw
        return True

    # 1) keep holdings inside the buffer
    for tkr, row in eligible.iterrows():
        if tkr in held and row["elig_rank"] <= config.BUFFER_RANK and len(selected) < config.N_HOLDINGS:
            try_add(tkr, row)

    # 2) fill the remaining slots with new names, best first
    for tkr, row in eligible.iterrows():
        if len(selected) >= config.N_HOLDINGS:
            break
        if tkr in held or tkr in selected or tkr in reasons:
            continue
        try_add(tkr, row)

    # 3) say why everything else was left out
    for tkr, row in scores.iterrows():
        if tkr in selected or tkr in reasons:
            continue
        if not row["uptrend"]:
            reasons[tkr] = "it closed below its 200-day moving average (trend filter)"
        elif tkr in held:
            reasons[tkr] = (f"it fell to #{int(row['elig_rank'])} among eligible stocks, past the "
                            f"#{config.BUFFER_RANK} sell buffer")
        else:
            reasons[tkr] = (f"it ranked #{int(row['elig_rank'])} among eligible stocks and the "
                            f"{config.N_HOLDINGS} slots were already filled")
    return selected, reasons


def select_shorts(scores: pd.DataFrame, held=()) -> tuple[list[str], dict[str, str]]:
    """The short book: the weakest stocks that are below their 200-day average.

    Mirror image of `select`: current shorts stay while they remain in a downtrend
    and within the SHORT_BUFFER_RANK weakest; open slots go to the weakest new names,
    subject to the short-side sector cap.
    """
    held = set(held)
    sw = config.short_weight()
    cand = scores[~scores["uptrend"]].sort_values("short_rank")
    selected, reasons, sector_w = [], {}, {}

    def try_add(tkr, row) -> bool:
        sec = row["sector"]
        if sector_w.get(sec, 0.0) + sw > config.SHORT_SECTOR_CAP + 1e-9:
            reasons[tkr] = f"{sec} was already at the {config.SHORT_SECTOR_CAP:.0%} short-side sector cap"
            return False
        selected.append(tkr)
        sector_w[sec] = sector_w.get(sec, 0.0) + sw
        return True

    for tkr, row in cand.iterrows():
        if tkr in held and row["short_rank"] <= config.SHORT_BUFFER_RANK and len(selected) < config.N_SHORTS:
            try_add(tkr, row)
    for tkr, row in cand.iterrows():
        if len(selected) >= config.N_SHORTS:
            break
        if tkr in held or tkr in selected or tkr in reasons:
            continue
        try_add(tkr, row)
    for tkr in held:
        if tkr in selected or tkr in reasons:
            continue
        if tkr not in scores.index:
            reasons[tkr] = "it left the index or lacks enough price history"
        elif scores.loc[tkr, "uptrend"]:
            reasons[tkr] = "it climbed back above its 200-day moving average, so the downtrend that justified the short is over"
        else:
            reasons[tkr] = (f"it improved to #{int(scores.loc[tkr, 'short_rank'])} among short candidates, "
                            f"past the #{config.SHORT_BUFFER_RANK} cover buffer")
    return selected, reasons


def exposure_scale(hist: pd.DataFrame, weights: dict[str, float]) -> tuple[float, float]:
    """(scale, estimated vol) for portfolio-level volatility targeting.

    `weights` are signed target weights (longs +, shorts and hedge -). The estimate is
    the annualized volatility of that whole book over the lookback, using only past
    prices. Scale = min(1, TARGET_VOL / vol): it can shrink the book, never lever it.
    """
    if not config.USE_VOL_TARGET or not weights:
        return 1.0, float("nan")
    tick = [t for t in weights if t in hist]
    r = hist[tick].pct_change().iloc[-config.VOL_TARGET_LOOKBACK:].fillna(0.0)
    if len(r) < 20:
        return 1.0, float("nan")
    port = r.mul(pd.Series({t: weights[t] for t in tick})).sum(axis=1)
    vol = float(port.std() * np.sqrt(252))
    return (min(1.0, config.TARGET_VOL / vol) if vol > 0 else 1.0), vol
