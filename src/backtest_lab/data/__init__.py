"""Market data: provider access, normalisation to close-timestamped bars, and the Parquet cache."""

from backtest_lab.data.bars import DataError, load_bars

__all__ = ["DataError", "load_bars"]
