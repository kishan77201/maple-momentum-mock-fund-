"""Maple Momentum Paper Fund — every number in the mandate lives here.

Change a rule ONLY between months, and log the change in the mandate's
rule-change table (date, old value, new value, reason).
"""
import os

# --- Fund ---------------------------------------------------------------
FUND_NAME = "Maple Momentum Multi-Strategy"
STRATEGY = "multi"                  # "multi" (four strategy sleeves), "long_short" or "long_only" (earlier designs)
START_CAPITAL = 500_000.00          # C$, paper money
BETA_START = "2026-12-07"           # beta: a labelled shakedown run on real prices, kept in beta.db
LIVE_START = "2027-01-04"           # official track record starts here, fresh, in fund.db
BETA_DB = os.environ.get("FUND_BETA_DB", "beta.db")
BENCHMARK = "XIU.TO"              # iShares S&P/TSX 60 Index ETF (primary benchmark)
EXTRA_BENCHMARKS = ["DBMF"]         # iMGP DBi Managed Futures Strategy ETF: a live hedge-fund-style comparison
# A 60/40 Canadian balanced portfolio (60% XIU, 40% XBB) is also computed.
# An equal-weight TSX 60 index is also computed from the universe's own prices, to
# separate the momentum effect from the plain equal-weighting effect.

# --- Multi-strategy: capital split between four sleeves -----------------
# Each sleeve runs its own rules on its own capital; capital is reset to these
# shares on the first trading day of each quarter. Macro and quant get the most.
SLEEVES = {"macro": 0.35, "quant": 0.30, "equity_ls": 0.20, "merger_arb": 0.15}
SLEEVE_NAMES = {"macro": "Global macro", "quant": "Quantitative trading",
                "equity_ls": "Long/short equity", "merger_arb": "Merger arbitrage", "": "Fund"}

# Macro and quant sleeves (ETFs across asset classes)
SLEEVE_TARGET_VOL = 0.10            # default volatility target for the ETF sleeves
MACRO_TARGET_VOL = 0.06             # global macro aims for ~6% annualized volatility (10% until 2026-11-30)
QUANT_TARGET_VOL = 0.10             # quantitative trading aims for ~10% annualized volatility
MACRO_REBALANCE = "weekly"          # "weekly" or "monthly" (first trading day of the period)
QUANT_REBALANCE = "monthly"         # quant rebalanced weekly until 2026-11-30
SLEEVE_MAX_GROSS = 2.0              # long + short positions at most 2x the sleeve's capital
ETF_MAX_WEIGHT = 0.60               # no single ETF above 60% of its sleeve
MACRO_BAND = 0.05                   # trade only if a position is >5 pp of the sleeve away from target
QUANT_BAND = 0.04                   # (quant: >4 pp), or if its direction changes
ETF_COST_BPS = float(os.environ.get("FUND_ETF_COST_BPS", "5"))   # these ETFs trade at 1-5 bp spreads
COV_LOOKBACK = 126                  # days of returns used to estimate sleeve volatility

# Merger arbitrage sleeve
DEAL_MAX_WEIGHT = 0.20              # at most 20% of the sleeve in any one deal
DEAL_MIN_SPREAD = 0.005             # enter only if the gross spread to the offer is 0.5% to 25%
DEAL_MAX_SPREAD = 0.25              # (a wider spread means the market doubts the deal)
DEAL_BREAK_STOP = 0.15              # exit if the target closes 15% below the entry price
DEAL_TAKE = 0.003                   # exit once the remaining spread is below 0.3%
ARB_ETF = "MNA"                     # IQ Merger Arbitrage ETF: holds the sleeve's uncommitted capital

# Cash: positive cash earns, and borrowed cash pays, the Bank of Canada policy rate (plus a spread to borrow)
CASH_INTEREST = True
RATE_TICKER = "CA_RATE"             # from canada_rates.csv
US_RATE_TICKER = "^IRX"             # US 13-week T-bill, for the currency-hedge cost
CASH_BORROW_SPREAD = 0.005
FX_HEDGE = True                     # US-dollar ETFs are hedged to C$: pay (or earn) the US minus Canadian rate gap
CURRENCY_ETFS = ("UUP", "FXE", "FXY", "FXC")   # explicit currency positions: not hedged

# Running a real fund: operating expenses (audit, administration, legal, data) and fees on outside money
OPEX_RATE = 0.0075                  # 0.75% a year of assets, accrued daily
MGMT_FEE = 0.02                     # outside investors pay 2% a year (or their negotiated rate)...
PERF_FEE = 0.20                     # ...and 20% of gains above their high-water mark, charged each January

# Short-sale recalls: the lender can demand stock back; the fund must then cover
RECALL_DAILY_P = 0.0005             # chance per short per day in normal markets (about 12% a year)
RECALL_STRESS_P = 0.01              # after a day when XIU falls more than 3%

# --- Long/short equity sleeve -------------------------------------------
N_HOLDINGS = 15                     # top-ranked eligible stocks held
BUFFER_RANK = 22                    # buy at eligible rank <= 15; keep holding until rank > 22
                                    # (cuts turnover; set equal to N_HOLDINGS to turn the buffer off)
MOM_LOOKBACK = 252                  # 12 months of trading days
MOM_SKIP = 21                       # skip the most recent month
VOL_LOOKBACK = 252                  # days used for volatility
TREND_MA = 200                      # trend filter: close > 200-day average
MIN_HISTORY = 253                   # days of history needed to be scored

# --- Short book (long_short only) ----------------------------------------
N_SHORTS = 14                       # short the 14 weakest stocks that are below their 200-day average
SHORT_BUFFER_RANK = 21              # short at short-rank <= 14; cover once it improves past rank 21
SHORT_BOOK = 0.70                   # target short exposure, as a share of NAV (5% per short)
SHORT_SECTOR_CAP = 0.30             # max short exposure per GICS sector
SHORT_STOP = 0.20                   # squeeze stop: cover if the close rises 20% above the lowest
                                    # close since shorting (momentum crashes come from short squeezes)
SHORT_TRIM = 0.08                   # cover back to target if a short grows above 8% of NAV
BORROW_COST = 0.01                  # annual stock-borrow fee on short market value (TSX 60 large caps)

# --- Net exposure hedge (long_short only) --------------------------------
USE_INDEX_HEDGE = True              # short XIU to keep net exposure at or below NET_MAX
NET_MAX = 0.50                      # long minus short (incl. hedge), as a share of NAV

# --- Mock hedge-fund fees (reporting only; NAV is shown gross and net) ---
MOCK_MGMT_FEE = 0.02                # 2% a year on NAV, accrued daily
MOCK_PERF_FEE = 0.20                # 20% of gains above the high-water mark, crystallized each year end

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

# Portfolio-level volatility targeting (Barroso & Santa-Clara 2015): at each rebalance,
# if the whole book's recent volatility (longs, shorts and hedge together) is above
# TARGET_VOL, every position is scaled down. Never scales above normal size.
# Research supports this most strongly for long/short momentum.
USE_VOL_TARGET = True
TARGET_VOL = 0.10                   # annualized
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
    """Equal weight per long slot, never above the position cap."""
    return min(INVESTED_FRACTION / N_HOLDINGS, MAX_POSITION)


def short_weight() -> float:
    """Equal weight per short slot (as a positive number)."""
    return SHORT_BOOK / N_SHORTS if N_SHORTS else 0.0


def long_short() -> bool:
    """True when the equity book shorts (the long/short design, or the equity sleeve of the multi-strategy fund)."""
    return STRATEGY in ("long_short", "multi")


def multi() -> bool:
    return STRATEGY == "multi"
