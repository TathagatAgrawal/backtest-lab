# SMA Crossover ("golden cross")

This preset teaches **indicators**, **crossovers**, **parameters** and a **stop loss**.

1. **Indicators.** Two simple moving averages of the close: `sma_fast` (length = the `fast` parameter) and `sma_slow` (length = the `slow` parameter). Lengths are linked to parameters (the `{x}` toggle) rather than typed in, so you can change them in one place and optimize them later.
2. **Long entry: `sma_fast` crosses above `sma_slow`.** "Crosses above" means fast > slow on this bar *and* fast ≤ slow on the previous bar, so the rule fires once, on the bar where the cross happens.
3. **Long exit: `sma_fast` crosses below `sma_slow`.**
4. **Stop loss: `sl_pct` (10%).** After the entry fills, a native stop order is placed 10% below the fill price. If price gaps through the stop, the engine fills at the gap price, as a real stop would.
5. **Constraint `fast < slow`.** Parameter combinations that violate it are rejected.

**Try this:** change `fast` to 20 and `slow` to 100. You'll get more trades, more whipsaws, and a different drawdown profile. Watch the preview chart update.
