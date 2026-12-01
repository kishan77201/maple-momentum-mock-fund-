# Rule comparison (SIMULATED backtest)

Period from 2021-01-04. Index membership is point-in-time only where universe_history.csv has dated changes; earlier dates mostly use today's TSX 60 list, which flatters momentum (survivorship bias): compare the variants with each other, not with the benchmark.

| Variant | Ann. return | XIU ann. return | Excess / yr | Volatility | Sharpe | Max drawdown | Beta to XIU | Avg gross | Avg net | Turnover / yr | Trades / yr | Stop-outs | Costs + borrow |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Multi-strategy (current rules): 35/30/20/15, macro 6% vol, quant monthly | 3.6% | 15.7% | -12.1% | 5.5% | 0.69 | -7.3% | 0.24 | 128.2% | 64.7% | 368.8% | 440 | 99 | C$24,590 |
| No leverage (each strategy at most 1x) | 3.3% | 15.7% | -12.4% | 4.3% | 0.80 | -5.9% | 0.19 | 99.5% | 54.4% | 252.5% | 437 | 99 | C$17,759 |
| Equal split 25/25/25/25 | 3.8% | 15.7% | -11.9% | 5.3% | 0.75 | -7.4% | 0.23 | 126.1% | 65.2% | 333.8% | 439 | 99 | C$23,856 |
| Global macro only | 1.1% | 15.7% | -14.6% | 6.2% | 0.23 | -15.3% | 0.31 | 95.0% | 84.7% | 219.2% | 113 | 0 | C$8,017 |
| Quantitative trading only | 4.3% | 15.7% | -11.4% | 10.2% | 0.48 | -20.9% | 0.23 | 180.2% | 48.4% | 706.9% | 125 | 0 | C$45,695 |
| Merger arbitrage only (ETF stand-in) | 0.6% | 15.7% | -15.1% | 4.8% | 0.15 | -11.2% | 0.15 | 98.4% | 98.4% | 34.4% | 4 | 0 | C$1,977 |
| Before 2026-11-30: quant weekly, macro 10% vol | 2.6% | 15.7% | -13.1% | 6.3% | 0.47 | -8.6% | 0.28 | 147.6% | 81.5% | 603.0% | 658 | 99 | C$32,378 |
| Quant weekly only | 2.8% | 15.7% | -12.9% | 5.3% | 0.57 | -7.5% | 0.22 | 127.1% | 63.9% | 537.9% | 616 | 99 | C$29,907 |
| Macro at 10% vol only | 3.2% | 15.7% | -12.5% | 6.5% | 0.55 | -9.1% | 0.31 | 148.4% | 82.1% | 433.5% | 479 | 99 | C$26,931 |
| Double costs + 2% borrow | 2.7% | 15.7% | -13.0% | 5.5% | 0.55 | -8.2% | 0.24 | 128.2% | 64.6% | 368.9% | 441 | 99 | C$48,052 |
| Per-stock costs over the whole backtest (spread + impact + commissions; from 2027-01-04 live) | 3.0% | 15.7% | -12.7% | 5.5% | 0.59 | -7.8% | 0.24 | 128.1% | 64.6% | 368.5% | 440 | 99 | C$40,180 |
| Previous design: TSX long/short only | 9.9% | 15.7% | -5.8% | 10.8% | 0.96 | -17.0% | 0.23 | 131.5% | 31.2% | 371.6% | 197 | 99 | C$48,441 |

## Strategy by strategy (the first version above)

Each strategy's own return on its own capital, after its costs, borrow and cash interest.

| Strategy | Capital share | Return / yr | Volatility | Sharpe | Worst drop | Correlation with XIU |
| --- | --- | --- | --- | --- | --- | --- |
| Global macro | 35% | 1.2% | 6.2% | 0.22 | -15.3% | 0.63 |
| Quantitative trading | 30% | 4.3% | 10.2% | 0.47 | -21.2% | 0.29 |
| Long/short equity | 20% | 9.0% | 10.7% | 0.85 | -18.3% | 0.27 |
| Merger arbitrage | 15% | 0.6% | 4.8% | 0.15 | -11.1% | 0.41 |
