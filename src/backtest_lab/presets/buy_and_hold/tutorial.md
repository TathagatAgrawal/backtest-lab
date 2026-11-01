# Buy & Hold

The simplest possible strategy, and the yardstick for every other one.

1. **No indicators.** It doesn't need any.
2. **Long entry: `always`.** On the first tradable bar the rule is true, so the strategy buys. While a position is open, further entry signals are ignored.
3. **No exit rule.** The position is held until the last bar, where every backtest closes open positions so the trade statistics are complete.
4. **Sizing: 99% of equity.** A 1% cash buffer covers commissions.

**Try this:** run it on `SPY`, then run another preset on the same symbol and dates and compare. If a strategy can't beat buy-and-hold after costs, its extra complexity isn't paying off.
