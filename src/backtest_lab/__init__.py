"""Stratify (working name): a strategy backtesting platform built on NautilusTrader.

The package is organised as a thin translation and orchestration layer:
``spec`` (the declarative strategy contract), ``catalog`` (indicators),
``compiler`` (spec -> signals), ``engine`` (NautilusTrader adapter),
``data`` (market data cache), ``store`` (persistence) and ``api`` (FastAPI).
"""

__version__ = "0.1.0"
