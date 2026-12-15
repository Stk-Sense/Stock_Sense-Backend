"""Strategy definition schema (JSON rule DSL, version 1) and semantic validation."""

from typing import Any, Iterator, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from strategy_dsl.indicators import CATALOG

MAX_GROUP_DEPTH = 5
MAX_CONDITIONS = 50
MAX_INDICATORS = 20


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class IndicatorSpec(_Model):
    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")
    type: str
    params: dict[str, float] = Field(default_factory=dict)


class PriceOperand(_Model):
    price: Literal["open", "high", "low", "close", "volume"]


class IndicatorOperand(_Model):
    indicator: str
    output: Optional[str] = None


class ValueOperand(_Model):
    value: float


Operand = Union[PriceOperand, IndicatorOperand, ValueOperand]


class Condition(_Model):
    left: Operand
    op: Literal["gt", "gte", "lt", "lte", "crosses_above", "crosses_below"]
    right: Operand


class AllGroup(_Model):
    all: list[Union[Condition, "AllGroup", "AnyGroup"]] = Field(min_length=1)


class AnyGroup(_Model):
    any: list[Union[Condition, AllGroup, "AnyGroup"]] = Field(min_length=1)


AllGroup.model_rebuild()
Rule = Union[Condition, AllGroup, AnyGroup]


class Sizing(_Model):
    percent_equity: float = Field(default=95.0, gt=0, le=100)


class StrategyDefinition(_Model):
    schema_version: Literal[1] = 1
    side: Literal["long", "short"] = "long"
    indicators: list[IndicatorSpec] = Field(default_factory=list)
    entry: Rule
    exit: Optional[Rule] = None
    sizing: Sizing = Field(default_factory=Sizing)
    stop_loss_pct: Optional[float] = Field(default=None, gt=0, lt=100)
    take_profit_pct: Optional[float] = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _require_exit_path(self) -> "StrategyDefinition":
        if self.exit is None and self.stop_loss_pct is None and self.take_profit_pct is None:
            raise ValueError("Strategy needs a way out: set exit, stop_loss_pct or take_profit_pct")
        return self


class ValidationIssue(BaseModel):
    path: str
    message: str


class DslValidationError(ValueError):
    """Raised when a strategy definition is invalid; carries every issue found."""

    def __init__(self, issues: list[ValidationIssue]) -> None:
        super().__init__("; ".join(f"{i.path}: {i.message}" for i in issues))
        self.issues = issues


def _walk_conditions(rule: Rule, path: str, depth: int = 1) -> Iterator[tuple[Condition, str, int]]:
    if isinstance(rule, Condition):
        yield rule, path, depth
        return
    key = "all" if isinstance(rule, AllGroup) else "any"
    for index, child in enumerate(getattr(rule, key)):
        yield from _walk_conditions(child, f"{path}.{key}.{index}", depth + 1)


def _check_indicators(definition: StrategyDefinition) -> Iterator[ValidationIssue]:
    if len(definition.indicators) > MAX_INDICATORS:
        yield ValidationIssue(path="indicators", message=f"At most {MAX_INDICATORS} indicators are allowed")

    seen: set[str] = set()
    for index, spec in enumerate(definition.indicators):
        path = f"indicators.{index}"
        if spec.id in seen:
            yield ValidationIssue(path=f"{path}.id", message=f"Duplicate indicator id '{spec.id}'")
        seen.add(spec.id)

        meta = CATALOG.get(spec.type)
        if meta is None:
            yield ValidationIssue(
                path=f"{path}.type",
                message=f"Unknown indicator '{spec.type}'. Available: {', '.join(sorted(CATALOG))}",
            )
            continue

        for name, value in spec.params.items():
            param = meta.params.get(name)
            param_path = f"{path}.params.{name}"
            if param is None:
                yield ValidationIssue(path=param_path, message=f"Unknown parameter for {spec.type}")
            elif param.kind is int and value != int(value):
                yield ValidationIssue(path=param_path, message="Must be a whole number")
            elif not param.minimum <= value <= param.maximum:
                yield ValidationIssue(
                    path=param_path, message=f"Must be between {param.minimum} and {param.maximum}"
                )

        if spec.type == "MACD":
            fast = spec.params.get("fast", meta.params["fast"].default)
            slow = spec.params.get("slow", meta.params["slow"].default)
            if fast >= slow:
                yield ValidationIssue(path=f"{path}.params", message="MACD fast period must be below slow period")


def _check_operand(operand: Operand, path: str, specs: dict[str, IndicatorSpec]) -> Iterator[ValidationIssue]:
    if not isinstance(operand, IndicatorOperand):
        return
    spec = specs.get(operand.indicator)
    if spec is None:
        yield ValidationIssue(path=f"{path}.indicator", message=f"Unknown indicator id '{operand.indicator}'")
        return
    meta = CATALOG.get(spec.type)
    if meta is None:
        return  # already reported against the indicator itself
    if operand.output is None:
        if len(meta.outputs) > 1:
            yield ValidationIssue(
                path=f"{path}.output", message=f"{spec.type} requires output: one of {', '.join(meta.outputs)}"
            )
    elif operand.output not in meta.outputs:
        yield ValidationIssue(
            path=f"{path}.output", message=f"{spec.type} has outputs: {', '.join(meta.outputs)}"
        )


def _check_rules(definition: StrategyDefinition) -> Iterator[ValidationIssue]:
    specs = {spec.id: spec for spec in definition.indicators}
    total = 0
    for name, rule in (("entry", definition.entry), ("exit", definition.exit)):
        if rule is None:
            continue
        for condition, path, depth in _walk_conditions(rule, name):
            total += 1
            if depth > MAX_GROUP_DEPTH:
                yield ValidationIssue(path=path, message=f"Rules may nest at most {MAX_GROUP_DEPTH} levels")
            yield from _check_operand(condition.left, f"{path}.left", specs)
            yield from _check_operand(condition.right, f"{path}.right", specs)
            if isinstance(condition.left, ValueOperand) and isinstance(condition.right, ValueOperand):
                yield ValidationIssue(path=path, message="Comparing two constants is always true or always false")
    if total > MAX_CONDITIONS:
        yield ValidationIssue(path="entry", message=f"At most {MAX_CONDITIONS} conditions are allowed")


def parse_definition(raw: Any) -> StrategyDefinition:
    """Parse and semantically validate a definition, raising ``DslValidationError`` with all issues."""
    try:
        definition = StrategyDefinition.model_validate(raw)
    except ValidationError as exc:
        raise DslValidationError(
            [
                ValidationIssue(path=".".join(str(p) for p in err["loc"]) or "definition", message=err["msg"])
                for err in exc.errors()
            ]
        ) from exc

    issues = [*_check_indicators(definition), *_check_rules(definition)]
    if issues:
        raise DslValidationError(issues)
    return definition
