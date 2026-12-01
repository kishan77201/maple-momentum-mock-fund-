# Rule comparison (SIMULATED backtest)

Period from 2021-01-04. Index membership is point-in-time only where universe_history.csv has dated changes; earlier dates mostly use today's TSX 60 list, which flatters momentum (survivorship bias): compare the variants with each other, not with the benchmark.

| Variant | Ann. return | XIU ann. return | Excess / yr | Volatility | Sharpe | Max drawdown | Beta to XIU | Avg gross | Avg net | Turnover / yr | Trades / yr | Stop-outs | Costs + borrow |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Live rules: L/S 100/70, hedge to 50% net, vol 10% | 7.6% | 15.7% | -8.1% | 10.8% | 0.76 | -20.4% | 0.23 | 132.4% | 30.9% | 356.5% | 190 | 101 | C$44,969 |
| No index hedge | 7.5% | 15.7% | -8.1% | 10.8% | 0.75 | -20.5% | 0.22 | 131.5% | 30.9% | 353.9% | 188 | 101 | C$44,564 |
| No vol target | 8.6% | 15.7% | -7.1% | 14.0% | 0.68 | -23.7% | 0.30 | 160.6% | 38.6% | 418.2% | 167 | 101 | C$55,484 |
| No short squeeze stop | 7.3% | 15.7% | -8.4% | 11.1% | 0.72 | -23.5% | 0.19 | 135.0% | 27.5% | 322.0% | 172 | 0 | C$42,954 |
| Light shorts (130/30 style) | 10.2% | 15.7% | -5.5% | 10.5% | 1.00 | -13.6% | 0.41 | 127.6% | 50.7% | 293.1% | 181 | 101 | C$38,649 |
| Near market-neutral (net max 10%) | 5.3% | 15.7% | -10.4% | 10.5% | 0.57 | -21.1% | 0.07 | 150.8% | 13.0% | 403.1% | 200 | 101 | C$51,029 |
| 30 bps costs + 2% borrow | 5.6% | 15.7% | -10.1% | 10.8% | 0.59 | -24.0% | 0.22 | 132.6% | 31.0% | 358.1% | 190 | 101 | C$110,088 |
| Long-only (previous design) | 18.1% | 15.7% | 2.5% | 14.2% | 1.25 | -11.4% | 0.86 | 97.2% | 97.2% | 179.8% | 69 | 0 | C$17,610 |
