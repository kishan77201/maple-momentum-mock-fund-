# Rule comparison (SIMULATED backtest)

Period from 2021-01-04. Backtests use today's TSX 60 list, which flatters momentum (survivorship bias): compare the variants with each other, not with the benchmark.

| Variant | Ann. return | XIU ann. return | Excess / yr | Volatility | Sharpe | Max drawdown | Turnover / yr | Trades / yr | Stop-outs | Costs paid | Avg cash |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Base: buffer 22, 15% stop, 10 bps | 13.8% | 15.7% | -1.9% | 13.3% | 1.05 | -17.9% | 245.2% | 90 | 96 | C$21,705 | 6.6% |
| No trailing stop | 19.1% | 15.7% | 3.4% | 14.3% | 1.30 | -11.1% | 182.8% | 71 | 0 | C$18,521 | 2.9% |
| No buffer (sell outside top 15) | 13.4% | 15.7% | -2.3% | 13.3% | 1.02 | -18.5% | 406.3% | 135 | 87 | C$36,161 | 6.1% |
| 20 bps costs | 13.4% | 15.7% | -2.3% | 13.3% | 1.02 | -18.4% | 245.4% | 91 | 96 | C$42,896 | 6.5% |
| 30 bps costs | 12.7% | 15.7% | -3.0% | 13.2% | 0.97 | -19.0% | 245.4% | 91 | 96 | C$63,211 | 6.6% |
| No stop + 30 bps costs | 18.3% | 15.7% | 2.7% | 14.3% | 1.25 | -11.5% | 182.6% | 71 | 0 | C$54,290 | 2.8% |
| Vol target 12% instead of stop | 16.3% | 15.7% | 0.6% | 12.3% | 1.29 | -10.0% | 173.0% | 83 | 0 | C$16,244 | 14.1% |
