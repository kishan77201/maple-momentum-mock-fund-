"""Investment universe: S&P/TSX 60 constituents with GICS sectors.

Two layers:
1. UNIVERSE: today's constituents, checked on 2026-11-29 against the published
   list as of 2026-01-31 (Wikipedia, sourced from TMX) and S&P DJI announcements
   through September 2026 (no TSX 60 changes found after 2025-12-22).
   Re-check every quarter: S&P's December review is announced in early December
   and takes effect around December 21. Watch the pending Anglo American-Teck
   merger, which would remove TECK-B.TO when it completes.
2. universe_history.csv (optional, point-in-time membership): one row per stint
   in the index, with columns ticker,sector,start_date,end_date. A blank start
   means "member before the data starts"; a blank end means "still a member".
   With it, backtests only rank stocks that were in the index ON THAT DATE,
   which removes most of the survivorship bias. Build it from S&P Dow Jones
   Indices' index-change announcements (search "S&P/TSX 60 index changes").

Tickers use Yahoo Finance format (".TO"; class shares use a dash, e.g. GIB-A.TO).
"""
from __future__ import annotations

import os
from functools import lru_cache

import pandas as pd

HISTORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "universe_history.csv")

UNIVERSE = {
    # Financials
    "RY.TO": "Financials", "TD.TO": "Financials", "BNS.TO": "Financials",
    "BMO.TO": "Financials", "CM.TO": "Financials", "NA.TO": "Financials",
    "MFC.TO": "Financials", "SLF.TO": "Financials", "POW.TO": "Financials", "IFC.TO": "Financials", "BN.TO": "Financials",
    "BAM.TO": "Financials", "FFH.TO": "Financials",
    # Energy
    "ENB.TO": "Energy", "TRP.TO": "Energy", "CNQ.TO": "Energy", "SU.TO": "Energy",
    "CVE.TO": "Energy", "IMO.TO": "Energy", "TOU.TO": "Energy",
    "PPL.TO": "Energy", "CCO.TO": "Energy",
    # Materials
    "ABX.TO": "Materials", "AEM.TO": "Materials", "WPM.TO": "Materials",
    "FNV.TO": "Materials", "K.TO": "Materials", "TECK-B.TO": "Materials",
    "NTR.TO": "Materials", "FM.TO": "Materials", "CCL-B.TO": "Materials",
    # Industrials
    "CNR.TO": "Industrials", "CP.TO": "Industrials", "WCN.TO": "Industrials",
    "TRI.TO": "Industrials", "WSP.TO": "Industrials", "CAE.TO": "Industrials",
    # Information Technology
    "SHOP.TO": "Information Technology", "CSU.TO": "Information Technology",
    "OTEX.TO": "Information Technology", "GIB-A.TO": "Information Technology",
    "CLS.TO": "Information Technology",
    # Consumer Discretionary
    "QSR.TO": "Consumer Discretionary", "GIL.TO": "Consumer Discretionary",
    "MG.TO": "Consumer Discretionary", "CTC-A.TO": "Consumer Discretionary",
    # Consumer Staples
    "ATD.TO": "Consumer Staples", "L.TO": "Consumer Staples",
    "MRU.TO": "Consumer Staples", "DOL.TO": "Consumer Staples",
    "WN.TO": "Consumer Staples", "SAP.TO": "Consumer Staples",
    # Communication Services
    "BCE.TO": "Communication Services", "T.TO": "Communication Services",
    "RCI-B.TO": "Communication Services",
    # Utilities
    "FTS.TO": "Utilities", "EMA.TO": "Utilities", "H.TO": "Utilities", "BIP-UN.TO": "Utilities",
    # Real Estate
    "FSV.TO": "Real Estate",
}


@lru_cache(maxsize=1)
def _history() -> pd.DataFrame | None:
    if not os.path.exists(HISTORY_FILE):
        return None
    h = pd.read_csv(HISTORY_FILE, parse_dates=["start_date", "end_date"])
    return h if not h.empty else None


def point_in_time() -> bool:
    return _history() is not None


def members_on(date) -> dict[str, str]:
    """{ticker: sector} for stocks in the index on `date`."""
    h = _history()
    if h is None:
        return dict(UNIVERSE)
    date = pd.Timestamp(date)
    m = h[(h["start_date"].isna() | (h["start_date"] <= date)) &
          (h["end_date"].isna() | (h["end_date"] > date))]
    return dict(zip(m["ticker"], m["sector"]))


def all_tickers() -> list[str]:
    """Every ticker that is or ever was a member (what the data loader downloads)."""
    h = _history()
    extra = [] if h is None else [t for t in h["ticker"].unique() if t not in UNIVERSE]
    return list(UNIVERSE) + extra


def sector_of(ticker: str) -> str:
    if ticker in UNIVERSE:
        return UNIVERSE[ticker]
    h = _history()
    if h is not None:
        m = h.loc[h["ticker"] == ticker, "sector"]
        if not m.empty:
            return m.iloc[-1]
    return "Unknown"
