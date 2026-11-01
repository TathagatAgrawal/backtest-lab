"""Strategy spec: Pydantic models, JSON Schema export, and semantic validation."""

from backtest_lab.spec.models import RunConfig, StrategySpec
from backtest_lab.spec.validate import SpecError, SpecValidationError, validate_spec

__all__ = ["RunConfig", "SpecError", "SpecValidationError", "StrategySpec", "validate_spec"]
