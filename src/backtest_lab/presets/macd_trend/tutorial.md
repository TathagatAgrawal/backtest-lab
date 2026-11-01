# MACD Trend (long and short)

This preset teaches **comparing two outputs of one indicator**, **constants** and **short selling**.

1. **Indicator.** `macd` has three outputs: `macd` (fast EMA − slow EMA), `signal` (an EMA of the MACD line) and `hist` (their difference).
2. **Long entry: ALL of** `macd.macd` crosses above `macd.signal`, and `macd.macd` > 0 (momentum turning up *within* an uptrend).
3. **Short entry** mirrors the long entry: a cross below while MACD is below zero.
4. **Exits** are the opposite crosses. If a short entry fires while long, the strategy exits the long first. It enters the short on the same bar only once flat.
5. **Shorting is enabled** in the Risk section (`allow_short`). This switches the simulated account to a margin account (1× leverage). Borrow costs are not modelled in this version.
6. **Stop loss: 7%** from the fill price, in the protective direction (below the entry for longs, above for shorts).

**Try this:** turn off shorting and delete the short rules. On a long-term uptrending index, shorts often reduce returns.
