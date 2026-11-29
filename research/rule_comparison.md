# Rule comparison (SIMULATED backtest)

Period from 2021-01-04. Index membership is point-in-time only where universe_history.csv has dated changes; earlier dates mostly use today's TSX 60 list, which flatters momentum (survivorship bias): compare the variants with each other, not with the benchmark.

| Variant | Ann. return | XIU ann. return | Excess / yr | Volatility | Sharpe | Max drawdown | Turnover / yr | Trades / yr | Stop-outs | Costs paid | Avg cash |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Live rules: buffer 22, no stop, 10 bps | 19.0% | 15.7% | 3.4% | 14.3% | 1.30 | -11.1% | 182.1% | 71 | 0 | C$18,384 | 2.9% |
| With 15% trailing stop | 13.8% | 15.7% | -1.9% | 13.2% | 1.04 | -17.9% | 244.5% | 90 | 96 | C$21,584 | 6.6% |
| No buffer (sell outside top 15) | 18.5% | 15.7% | 2.8% | 14.0% | 1.28 | -12.2% | 349.9% | 116 | 0 | C$34,768 | 2.7% |
| 20 bps costs | 18.6% | 15.7% | 3.0% | 14.3% | 1.27 | -11.2% | 182.1% | 70 | 0 | C$36,375 | 3.0% |
| 30 bps costs | 18.3% | 15.7% | 2.6% | 14.3% | 1.25 | -11.5% | 182.0% | 71 | 0 | C$53,925 | 2.8% |
| Stop + 30 bps costs | 12.8% | 15.7% | -2.9% | 13.3% | 0.98 | -19.0% | 245.1% | 91 | 96 | C$63,029 | 6.5% |
| Vol target 12% | 16.3% | 15.7% | 0.6% | 12.4% | 1.28 | -10.0% | 172.3% | 83 | 0 | C$16,177 | 14.2% |
