"""StockSense strategy DSL: indicator catalog, rule schema, validation and compiler."""

from strategy_dsl.compiler import RuleStrategy
from strategy_dsl.indicators import CATALOG, create_indicator, describe_catalog
from strategy_dsl.schema import (
    DslValidationError,
    StrategyDefinition,
    ValidationIssue,
    parse_definition,
)

__all__ = [
    "CATALOG",
    "DslValidationError",
    "RuleStrategy",
    "StrategyDefinition",
    "ValidationIssue",
    "create_indicator",
    "describe_catalog",
    "parse_definition",
]
