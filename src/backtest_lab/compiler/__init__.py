"""Compiler: turns a validated spec + parameters + bars into an engine-agnostic signal plan."""

from backtest_lab.compiler.compile import SignalPlan, compile_plan

__all__ = ["SignalPlan", "compile_plan"]
