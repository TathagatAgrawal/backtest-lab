# Bollinger Breakout

This preset teaches **multi-output indicators**, **volume confirmation** and **trailing stops**.

1. **Indicators.** `bb` is a Bollinger Bands indicator with three outputs: `upper`, `middle` and `lower`. When you pick it as an operand, you also choose which output. `vol_avg` is a 20-bar SMA of **volume** (any price field can be an indicator's source).
2. **Long entry: ALL of**
   - `close` crosses above `bb.upper` (a volatility breakout), and
   - `volume` is above `vol_avg` (the breakout has participation).
3. **Long exit: `close` crosses below `bb.middle`.**
4. **Trailing stop: `trail_pct` (8%).** A native trailing-stop order follows the price up and never moves down, so it locks in gains on a strong run.

**Try this:** set `bb_std` to 2.5. You'll get fewer, stronger breakouts. Then compare the win rate and the number of trades.
