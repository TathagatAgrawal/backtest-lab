# Donchian Breakout

This preset teaches **lookback (`shift`)** and avoiding a common self-referencing mistake.

1. **Indicators.** `upper` is the highest high of the last `entry_len` bars. `lower` is the lowest low of the last `exit_len` bars.
2. **Long entry: `close` > `upper` from 1 bar ago.** The **shift of 1** matters. Today's 55-bar high *includes today's high*, and the close can never be above today's high, so without the shift the rule would almost never fire. Comparing to *yesterday's* channel asks "did we break out of the prior range?".
3. **Long exit: `close` < `lower` from 1 bar ago.**
4. Shifts can only look **back** (0 or more bars). The builder can't express a negative shift, so a rule can never peek at future data.

**Try this:** set the shift on the entry condition to 0 and watch the number of trades collapse in the preview.
