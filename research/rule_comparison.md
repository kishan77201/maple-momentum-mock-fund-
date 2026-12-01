# Rule comparison (SIMULATED backtest)

Period from 2021-01-04. Index membership is point-in-time only where universe_history.csv has dated changes; earlier dates mostly use today's TSX 60 list, which flatters momentum (survivorship bias): compare the variants with each other, not with the benchmark.

| Variant | Ann. return | XIU ann. return | Excess / yr | Volatility | Sharpe | Max drawdown | Beta to XIU | Avg gross | Avg net | Turnover / yr | Trades / yr | Stop-outs | Costs + borrow |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Multi-strategy: 35/30/20/15, 10% vol, up to 2x | 3.8% | 15.7% | -11.8% | 6.3% | 0.66 | -7.2% | 0.28 | 147.6% | 81.5% | 600.7% | 650 | 101 | C$33,102 |
| No leverage (each strategy at most 1x) | 4.4% | 15.7% | -11.3% | 4.4% | 1.03 | -4.9% | 0.20 | 103.7% | 58.1% | 351.8% | 644 | 101 | C$21,469 |
| Equal split 25/25/25/25 | 4.2% | 15.7% | -11.4% | 5.8% | 0.77 | -6.9% | 0.25 | 139.9% | 77.1% | 520.3% | 652 | 101 | C$30,802 |
| Global macro only | 1.5% | 15.7% | -14.2% | 10.2% | 0.21 | -22.8% | 0.50 | 154.3% | 135.1% | 403.6% | 152 | 0 | C$14,777 |
| Quantitative trading only | 2.5% | 15.7% | -13.2% | 9.7% | 0.32 | -19.5% | 0.14 | 177.1% | 46.6% | 1270.7% | 299 | 0 | C$64,761 |
| Merger arbitrage only (ETF stand-in) | 2.0% | 15.7% | -13.7% | 4.8% | 0.43 | -10.5% | 0.15 | 97.7% | 97.7% | 35.5% | 3 | 0 | C$2,096 |
| Proposal A: quant trades monthly | 4.4% | 15.7% | -11.3% | 6.5% | 0.72 | -7.6% | 0.31 | 148.6% | 82.2% | 429.4% | 471 | 101 | C$27,398 |
| Proposal B: macro at 6% volatility | 4.0% | 15.7% | -11.7% | 5.3% | 0.79 | -6.4% | 0.21 | 127.0% | 63.7% | 536.7% | 608 | 101 | C$30,561 |
| Proposals A + B together | 4.8% | 15.7% | -10.9% | 5.5% | 0.90 | -6.1% | 0.24 | 128.1% | 64.5% | 362.5% | 430 | 101 | C$24,940 |
| Double costs + 2% borrow | 2.8% | 15.7% | -12.9% | 6.3% | 0.49 | -8.7% | 0.28 | 147.7% | 81.4% | 601.0% | 650 | 101 | C$64,191 |
| Previous design: TSX long/short only | 10.2% | 15.7% | -5.5% | 10.8% | 0.98 | -16.3% | 0.22 | 132.0% | 30.9% | 353.7% | 188 | 101 | C$47,420 |

## Strategy by strategy (the first version above)

Each strategy's own return on its own capital, after its costs, borrow and cash interest.

| Strategy | Capital share | Return / yr | Volatility | Sharpe | Worst drop | Correlation with XIU |
| --- | --- | --- | --- | --- | --- | --- |
| Global macro | 35% | 1.6% | 10.2% | 0.21 | -22.5% | 0.63 |
| Quantitative trading | 30% | 3.1% | 9.7% | 0.36 | -18.6% | 0.19 |
| Long/short equity | 20% | 10.0% | 10.7% | 0.94 | -16.8% | 0.26 |
| Merger arbitrage | 15% | 2.0% | 4.8% | 0.43 | -10.5% | 0.41 |

## Strategy by strategy: Proposals A + B together

| Strategy | Capital share | Return / yr | Volatility | Sharpe | Worst drop | Correlation with XIU |
| --- | --- | --- | --- | --- | --- | --- |
| Global macro | 35% | 2.5% | 6.2% | 0.42 | -14.6% | 0.63 |
| Quantitative trading | 30% | 5.4% | 10.2% | 0.57 | -20.2% | 0.29 |
| Long/short equity | 20% | 10.1% | 10.8% | 0.95 | -16.8% | 0.26 |
| Merger arbitrage | 15% | 1.9% | 4.8% | 0.42 | -10.5% | 0.41 |
