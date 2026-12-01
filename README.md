# Maple Momentum Paper Fund

A rules-based C$500,000 paper fund on the S&P/TSX 60. It trades at **real opening prices from Yahoo Finance** and is marked at each day's close.

**The rules decide every trade; AI only explains it.** Every trade is stored with a fact record and a plain-English rationale. A monthly fund letter and a public dashboard track the fund against XIU.

The rules are in the mandate doc, and every number in it lives in `config.py`.

## Quick start

```bash
pip install -r requirements.txt

# 1. Offline smoke test with synthetic prices (results are meaningless; it only proves the code runs)
python run.py backtest --start 2023-01-03 --end 2024-06-28 --demo

# 2. Simulated backtest on REAL Yahoo Finance prices
python run.py backtest --start 2021-01-04

# 3. Decide the open rules: run every variant side by side on real prices
python run.py compare --start 2021-01-04      # writes reports/rule_comparison.md

# 4. Go live: run once after the close on your start date, then every trading day
python run.py daily --llm                     # also rebuilds the website in docs/
python run.py site                            # rebuild the website on its own

# Tests (synthetic data, no internet)
python -m pytest -q
```

## Real prices: how it works

- `data.py` downloads **adjusted daily opens and closes** (dividends included) for the TSX 60 and XIU from Yahoo Finance through the `yfinance` library. It is free and needs no account.
- The morning run (GitHub Actions, about 9:50 am Toronto) decides on the previous day's closes and fills any trades at that morning's real opening price plus costs.
- The evening run (5:30 pm Toronto) fetches the day's real closes and marks the portfolio to market. If the morning run was missed, the evening run makes the same trades at the same opening prices.
- `--demo` is the only thing that uses fake prices. Never use it for the live fund.
- `yfinance` is unofficial and can break or have gaps. If a day's data is missing, the run skips it and catches up next time.

## The website (GitHub Pages)

`python run.py site` (and every daily run) builds the public website into `docs/`:

| Page | What it shows |
| --- | --- |
| `index.html` | Home page: the latest trade "ticket" with its reason, performance vs XIU / equal-weight TSX 60, the six rules, research findings, monthly letters, About the manager |
| `dashboard.html` | Live dashboard: NAV, risk stats, growth chart, holdings, the last 25 trades with rationales |
| `letters/*.html` | Each monthly fund letter |
| `site.json` | Data the home page reads (rebuilt daily) |

The page design lives in `site/index.html`; edit that, not `docs/index.html`. Before launch, the site shows "No track record yet" on purpose.

To publish: **Settings → Pages → Deploy from a branch → `main` / `/docs`**. The site will be at `https://kishan77201.github.io/maple-momentum-mock-fund-/`.

## How a day works

1. Decisions use closes up to **yesterday**. Fills happen at **today's close**, with no look-ahead.
2. **On the first trading day of each month, the fund rebalances.**
   - It scores stocks on risk-adjusted 12-1 momentum and keeps only those above their 200-day average.
   - New positions come only from the **top 15** eligible names.
   - A holding is kept until it falls past **#22** (the sell buffer) or fails the trend filter.
   - Positions are about 6.5% each, with at most 30% in any sector. Sells happen before buys.
3. **On every other day, it runs the risk checks.**
   - (The 15% trailing stop is switched off: it lowered return and Sharpe and deepened drawdowns in the real-price backtest. `USE_TRAILING_STOP` keeps it available for testing.)
   - Trim any position that grows above 12% of NAV.
4. Each trade costs 10 bps (the base case), only whole shares are bought, and at least 2% of NAV stays in cash.

## Files

| File | What it does |
| --- | --- |
| `config.py` | Every mandate parameter |
| `universe.py` | TSX 60 tickers and sectors. **Verify against the current index before going live.** |
| `data.py` | Yahoo Finance adjusted closes, or synthetic demo data |
| `strategy.py` | Scoring, the buy/sell buffer, and the sector cap (pure functions) |
| `engine.py` | One trading day: risk checks or rebalance, fills, NAV |
| `rationale.py` | AI or template trade explanations, built from facts only |
| `report.py` | Monthly fund letter (Markdown) |
| `dashboard.py` | Live dashboard page |
| `sitebuild.py` | Builds the whole website into `docs/` |
| `site/index.html` | Home page design (edit this one) |
| `universe_history.example.csv` | Template for point-in-time TSX 60 membership |
| `tests/test_fund.py` | Accounting, limits, no-look-ahead, buffer and universe tests |
| `run.py` | Command line: `daily`, `backtest`, `compare`, `letter`, `site` |
| `.github/workflows/daily.yml` | Free daily automation on GitHub Actions |

## Automate it (free)

1. Push this folder to a GitHub repo.
2. Add `ANTHROPIC_API_KEY` under **Settings → Secrets and variables → Actions**.
3. The workflow runs every weekday at 22:30 UTC, after the TSX close. It commits `fund.db`, new letters and the dashboard back to the repo.
4. On your start date, trigger the first run by hand from the **Actions** tab.

## Before you go live (December 1, 2026)

- [x] Check `universe.py` against the current S&P/TSX 60 constituents (done 2026-11-29; re-check after S&P's December review).
- [x] Rule comparison on real prices (`research/rule_comparison.md`, rebuilt by GitHub Actions whenever the rules change). Trailing stop switched off on 2026-11-29 and logged in the mandate.
- [ ] Set `FUND_RISK_FREE_RATE` to the current 3-month T-bill yield.
- [ ] Freeze the rules. From go-live, change them only between months, with a logged reason.
- [ ] Write the portfolio manager commentary in each monthly letter yourself.

## Improvements built in

- **Point-in-time universe.** `universe_history.csv` already holds the verified December 22, 2025 changes (CLS and FFH in; AQN and CAR.UN out). Add older changes from S&P Dow Jones Indices' TSX 60 change announcements. Backtests will then only rank stocks that were in the index on each date. This is the biggest fix for survivorship bias.
- **Volatility targeting (test only).** Set `USE_VOL_TARGET = True` to scale the whole portfolio down when its recent volatility is above 12%. `compare` tests it against the trailing stop.
- **Extra benchmarks.** FCCM (a live Canadian momentum ETF) and an equal-weight TSX 60 built from the fund's own price data. Letters and the website show all three.
- **Attribution.** Each letter splits the month's result against the equal-weight TSX 60 into sector bets (allocation) and stock picks (selection).
- **Price cache.** Every successful download is saved to `data/prices.csv.gz`. If Yahoo fails, the run uses the cache and prints a warning.
- **Tests.** 10 automated checks, which GitHub runs before every daily update.

## Known limitations

- Fills are simulated, and cash earns no interest.
- Yahoo Finance data is unofficial.
- Backtests use today's TSX 60 list (survivorship bias), so they flatter momentum. Use `compare` to rank rule variants against each other, not to claim a return.
