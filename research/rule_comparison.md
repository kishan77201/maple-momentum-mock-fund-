# Rule comparison (SIMULATED backtest)

Period from 2021-01-04. Index membership is point-in-time only where universe_history.csv has dated changes; earlier dates mostly use today's TSX 60 list, which flatters momentum (survivorship bias): compare the variants with each other, not with the benchmark.

| Variant | Ann. return | XIU ann. return | Excess / yr | Volatility | Sharpe | Max drawdown | Beta to XIU | Avg gross | Avg net | Turnover / yr | Trades / yr | Stop-outs | Costs + borrow |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Multi-strategy (current rules): 35/30/20/15, macro 6% vol, quant monthly | 4.8% | 15.7% | -10.9% | 5.5% | 0.90 | -6.1% | 0.24 | 128.1% | 64.5% | 362.5% | 430 | 101 | C$24,939 |
| No leverage (each strategy at most 1x) | 4.7% | 15.7% | -10.9% | 4.3% | 1.12 | -4.7% | 0.19 | 99.8% | 54.6% | 248.1% | 425 | 101 | C$18,102 |
| Equal split 25/25/25/25 | 5.0% | 15.7% | -10.7% | 5.3% | 0.96 | -6.1% | 0.23 | 126.1% | 65.1% | 328.6% | 431 | 101 | C$24,208 |
| Global macro only | 2.4% | 15.7% | -13.2% | 6.2% | 0.44 | -14.5% | 0.31 | 94.8% | 84.6% | 219.3% | 113 | 0 | C$8,226 |
| Quantitative trading only | 5.3% | 15.7% | -10.4% | 10.2% | 0.57 | -20.0% | 0.23 | 180.2% | 48.6% | 698.0% | 122 | 0 | C$46,421 |
| Merger arbitrage only (ETF stand-in) | 2.0% | 15.7% | -13.7% | 4.8% | 0.43 | -10.5% | 0.15 | 97.7% | 97.7% | 35.5% | 3 | 0 | C$2,096 |
| Before 2026-11-30: quant weekly, macro 10% vol | 3.8% | 15.7% | -11.8% | 6.3% | 0.66 | -7.2% | 0.28 | 147.6% | 81.4% | 600.7% | 650 | 101 | C$33,102 |
| Quant weekly only | 4.0% | 15.7% | -11.7% | 5.3% | 0.79 | -6.4% | 0.21 | 127.0% | 63.7% | 536.7% | 608 | 101 | C$30,560 |
| Macro at 10% vol only | 4.4% | 15.7% | -11.3% | 6.5% | 0.72 | -7.6% | 0.31 | 148.6% | 82.2% | 429.4% | 471 | 101 | C$27,397 |
| Double costs + 2% borrow | 3.9% | 15.7% | -11.7% | 5.5% | 0.76 | -7.1% | 0.24 | 128.1% | 64.5% | 362.8% | 430 | 101 | C$48,719 |
| Previous design: TSX long/short only | 10.2% | 15.7% | -5.5% | 10.8% | 0.98 | -16.3% | 0.22 | 132.0% | 30.9% | 353.7% | 188 | 101 | C$47,420 |

## Strategy by strategy (the first version above)

Each strategy's own return on its own capital, after its costs, borrow and cash interest.

| Strategy | Capital share | Return / yr | Volatility | Sharpe | Worst drop | Correlation with XIU |
| --- | --- | --- | --- | --- | --- | --- |
| Global macro | 35% | 2.5% | 6.2% | 0.42 | -14.6% | 0.63 |
| Quantitative trading | 30% | 5.4% | 10.2% | 0.57 | -20.2% | 0.29 |
| Long/short equity | 20% | 10.1% | 10.8% | 0.95 | -16.8% | 0.26 |
| Merger arbitrage | 15% | 1.9% | 4.8% | 0.42 | -10.5% | 0.41 |
