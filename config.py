"""Maple Momentum Paper Fund — every number in the mandate lives here.

Change a rule ONLY between months, and log the change in the mandate's
rule-change table (date, old value, new value, reason).
"""
import os

# --- Fund ---------------------------------------------------------------
FUND_NAME = "Maple Momentum Paper Fund"
START_CAPITAL = 500_000.00          # C$, paper money
LIVE_START = "2026-12-01"           # first trading day of the live track record; the
                                    # daily job does nothing before this date
BENCHMARK = "XIU.TO"              # iShares S&P/TSX 60 Index ETF (primary benchmark)
EXTRA_BENCHMARKS = ["FCCM.NE"]      # Fidelity Canadian Momentum ETF, listed on Cboe Canada (Yahoo ".NE")
# An equal-weight TSX 60 index is also computed from the universe's own prices, to
# separate the momentum effect from the plain equal-weighting effect.

# --- Strategy -----------------------------------------------------------
N_HOLDINGS = 15                     # top-ranked eligible stocks held
BUFFER_RANK = 22                    # buy at eligible rank <= 15; keep holding until rank > 22
                                    # (cuts turnover; set equal to N_HOLDINGS to turn the buffer off)
MOM_LOOKBACK = 252                  # 12 months of trading days
MOM_SKIP = 21                       # skip the most recent month
VOL_LOOKBACK = 252                  # days used for volatility
TREND_MA = 200                      # trend filter: close > 200-day average
MIN_HISTORY = 253                   # days of history needed to be scored

# --- Portfolio construction & risk limits --------------------------------
INVESTED_FRACTION = 0.98            # 98% invested, 2% cash buffer
MAX_POSITION = 0.10                 # max target weight per stock
TRIM_TRIGGER = 0.12                 # trim back to target if drift exceeds this
SECTOR_CAP = 0.30                   # max weight per GICS sector
MIN_CASH = 0.02                     # minimum cash as share of NAV
USE_TRAILING_STOP = False           # OFF at launch (decided 2026-11-29). Real-price comparison,
                                    # 2021-01 to 2026-11: no stop 19.1%/yr, Sharpe 1.30, max drop -11.1%
                                    # vs 15% stop 13.8%/yr, Sharpe 1.05, max drop -17.9%. See research/.
TRAILING_STOP = 0.15                # sell if close falls 15% below peak since purchase
TRADE_THRESHOLD = 0.01              # resize only if >1 percentage point off target

# Portfolio-level volatility targeting (Barroso & Santa-Clara 2015). TEST ONLY until
# `run.py compare` shows it helps: at each rebalance, if the selected portfolio's
# recent volatility is above TARGET_VOL, every position is scaled down and the
# rest stays in cash. Never scales above normal size (no leverage).
USE_VOL_TARGET = False
TARGET_VOL = 0.12                   # annualized
VOL_TARGET_LOOKBACK = 126           # ~6 months of daily returns

# --- Execution ----------------------------------------------------------
COST_BPS = float(os.environ.get("FUND_COST_BPS", "10"))  # base case per trade, each side;
                                    # stress-tested at 20 and 30 bps by `run.py compare`

# --- Reporting ----------------------------------------------------------
# Set to the current 3-month Government of Canada T-bill yield (e.g. 0.0275 for 2.75%).
RISK_FREE_RATE = float(os.environ.get("FUND_RISK_FREE_RATE", "0.0"))

# --- Storage & AI -------------------------------------------------------
DB_PATH = os.environ.get("FUND_DB", "fund.db")
LETTERS_DIR = "letters"
LLM_MODEL = os.environ.get("FUND_LLM_MODEL", "claude-haiku-5-5")


def target_weight() -> float:
    """Equal weight per slot, never above the position cap."""
    return min(INVESTED_FRACTION / N_HOLDINGS, MAX_POSITION)
