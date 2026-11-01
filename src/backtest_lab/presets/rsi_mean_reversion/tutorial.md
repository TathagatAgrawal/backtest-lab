# RSI Mean Reversion

This preset teaches **AND groups**, **thresholds** and **trend filters**.

1. **Indicators.** A very short RSI (`rsi`, default length 2) to detect short-term pullbacks, and a 200-bar SMA (`trend`) as the long-term trend.
2. **Long entry: an ALL group** (logical AND) with two conditions:
   - `close` is above `trend`, so we only buy dips in an uptrend;
   - `rsi` is below `oversold`, meaning the market just sold off hard.
3. **Long exit: `rsi` above `exit_level`.** Once the bounce has happened, take the profit.
4. **No stop loss.** Mean-reversion systems often perform worse with tight stops, because they buy into weakness on purpose. Try adding one in the Risk section and compare.

**Try this:** remove the trend filter (delete the first condition) and rerun. Buying every dip without the trend filter is usually much worse in bear markets.
