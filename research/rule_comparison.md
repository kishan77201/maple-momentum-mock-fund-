# Rule comparison (SIMULATED backtest)

Period from 2021-01-04. Index membership is point-in-time only where universe_history.csv has dated changes; earlier dates mostly use today's TSX 60 list, which flatters momentum (survivorship bias): compare the variants with each other, not with the benchmark.

| Variant | Ann. return | XIU ann. return | Excess / yr | Volatility | Sharpe | Max drawdown | Beta to XIU | Avg gross | Avg net | Turnover / yr | Trades / yr | Stop-outs | Costs + borrow |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Live rules: L/S 100/70, hedge to 50% net, vol 10% | 8.4% | 15.7% | -7.2% | 10.9% | 0.80 | -20.2% | 0.22 | 132.5% | 30.8% | 354.7% | 187 | 97 | C$45,662 |
| No index hedge | 8.4% | 15.7% | -7.3% | 10.9% | 0.80 | -20.2% | 0.22 | 131.8% | 30.7% | 352.4% | 186 | 97 | C$45,283 |
| No vol target | 9.6% | 15.7% | -6.1% | 14.0% | 0.73 | -24.1% | 0.30 | 160.5% | 38.3% | 416.6% | 166 | 97 | C$56,426 |
| No short squeeze stop | 7.5% | 15.7% | -8.1% | 11.1% | 0.71 | -24.0% | 0.19 | 135.1% | 27.4% | 322.3% | 171 | 0 | C$43,228 |
| Light shorts (130/30 style) | 11.0% | 15.7% | -4.7% | 10.5% | 1.05 | -13.3% | 0.41 | 127.1% | 50.7% | 291.6% | 181 | 97 | C$39,274 |
| Near market-neutral (net max 10%) | 5.6% | 15.7% | -10.1% | 10.5% | 0.57 | -21.7% | 0.07 | 151.0% | 13.0% | 401.6% | 198 | 97 | C$51,571 |
| 30 bps costs + 2% borrow | 6.5% | 15.7% | -9.2% | 10.9% | 0.64 | -23.6% | 0.22 | 132.8% | 30.7% | 356.7% | 188 | 97 | C$111,751 |
| Long-only (previous design) | 19.2% | 15.7% | 3.5% | 14.3% | 1.30 | -11.1% | 0.87 | 97.1% | 97.1% | 181.9% | 70 | 0 | C$18,384 |
