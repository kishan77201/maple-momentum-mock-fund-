# Rule comparison (SIMULATED backtest)

Period from 2021-01-04. Index membership is point-in-time only where universe_history.csv has dated changes; earlier dates mostly use today's TSX 60 list, which flatters momentum (survivorship bias): compare the variants with each other, not with the benchmark.

| Variant | Ann. return | XIU ann. return | Excess / yr | Volatility | Sharpe | Max drawdown | Turnover / yr | Trades / yr | Stop-outs | Costs paid | Avg cash |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Live rules: buffer 22, no stop, 10 bps | 19.1% | 15.7% | 3.4% | 14.3% | 1.30 | -11.1% | 181.5% | 70 | 0 | C$18,348 | 2.9% |
| With 15% trailing stop | 13.8% | 15.7% | -1.9% | 13.2% | 1.04 | -17.9% | 244.3% | 90 | 96 | C$21,585 | 6.6% |
| No buffer (sell outside top 15) | 18.5% | 15.7% | 2.8% | 14.0% | 1.28 | -12.2% | 349.5% | 116 | 0 | C$34,767 | 2.7% |
| 20 bps costs | 18.7% | 15.7% | 3.0% | 14.3% | 1.28 | -11.2% | 181.9% | 70 | 0 | C$36,375 | 3.0% |
| 30 bps costs | 18.3% | 15.7% | 2.7% | 14.3% | 1.25 | -11.5% | 181.8% | 71 | 0 | C$53,925 | 2.8% |
| Stop + 30 bps costs | 12.8% | 15.7% | -2.9% | 13.2% | 0.98 | -19.0% | 244.8% | 91 | 96 | C$63,029 | 6.6% |
| Vol target 12% | 16.3% | 15.7% | 0.7% | 12.4% | 1.29 | -10.0% | 172.1% | 83 | 0 | C$16,177 | 14.2% |
