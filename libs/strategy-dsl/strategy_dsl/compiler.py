"""Compile a validated strategy definition into an event-driven engine strategy."""

import uuid
from dataclasses import dataclass
from typing import Optional

from engine.models.candle import Bar
from engine.models.order import OrderType
from engine.models.trade import Trade
from engine.strategy.base import Strategy
from strategy_dsl.indicators import CATALOG, Outputs, create_indicator
from strategy_dsl.schema import (
    AllGroup,
    AnyGroup,
    Condition,
    IndicatorOperand,
    Operand,
    PriceOperand,
    Rule,
    StrategyDefinition,
)


@dataclass(frozen=True, slots=True)
class _Snapshot:
    """Everything a rule may read at one point in time."""

    bar: Bar
    indicators: dict[str, Outputs]


class RuleStrategy(Strategy):
    """Evaluates entry and exit rules on each closed bar.

    Decisions use data up to and including the closed bar; the engine fills the
    resulting market order at the next bar's open. Stop-loss and take-profit orders
    rest from the bar after the entry fill and cancel each other (OCO). If both
    trigger in one bar the stop wins, which is the conservative assumption.
    """

    def __init__(self, definition: StrategyDefinition) -> None:
        super().__init__()
        self.definition = definition
        self._indicators = {spec.id: create_indicator(spec.type, spec.params) for spec in definition.indicators}
        self._default_output = {spec.id: CATALOG[spec.type].outputs[0] for spec in definition.indicators}
        self._previous: Optional[_Snapshot] = None
        self._entry_order_id: Optional[uuid.UUID] = None
        self._bracket_ids: set[uuid.UUID] = set()

    # Rule evaluation

    def _value(self, operand: Operand, snapshot: _Snapshot) -> Optional[float]:
        if isinstance(operand, PriceOperand):
            return getattr(snapshot.bar, operand.price)
        if isinstance(operand, IndicatorOperand):
            output = operand.output or self._default_output[operand.indicator]
            return snapshot.indicators[operand.indicator][output]
        return operand.value

    def _condition(self, condition: Condition, now: _Snapshot) -> bool:
        left = self._value(condition.left, now)
        right = self._value(condition.right, now)
        if left is None or right is None:
            return False  # still warming up

        op = condition.op
        if op == "gt":
            return left > right
        if op == "gte":
            return left >= right
        if op == "lt":
            return left < right
        if op == "lte":
            return left <= right

        if self._previous is None:
            return False
        prev_left = self._value(condition.left, self._previous)
        prev_right = self._value(condition.right, self._previous)
        if prev_left is None or prev_right is None:
            return False
        if op == "crosses_above":
            return prev_left <= prev_right and left > right
        return prev_left >= prev_right and left < right  # crosses_below

    def _rule(self, rule: Optional[Rule], now: _Snapshot) -> bool:
        if rule is None:
            return False
        if isinstance(rule, Condition):
            return self._condition(rule, now)
        if isinstance(rule, AllGroup):
            return all(self._rule(child, now) for child in rule.all)
        assert isinstance(rule, AnyGroup)
        return any(self._rule(child, now) for child in rule.any)

    # Engine callbacks

    def on_bar(self, bar: Bar) -> None:
        now = _Snapshot(bar, {key: indicator.update(bar) for key, indicator in self._indicators.items()})

        if self.get_position(bar.symbol).is_open:
            if self._rule(self.definition.exit, now):
                self._cancel_brackets()
                self.close_position(bar.symbol)
        else:
            self._bracket_ids.clear()  # a forced liquidation may have dropped them
            if self._rule(self.definition.entry, now):
                self._enter(bar)

        self._previous = now

    def on_trade(self, trade: Trade) -> None:
        if trade.order_id == self._entry_order_id:
            self._entry_order_id = None
            self._place_brackets(trade)
        elif trade.order_id in self._bracket_ids:
            self._bracket_ids.discard(trade.order_id)
            self._cancel_brackets()

    # Order helpers

    def _enter(self, bar: Bar) -> None:
        # Sized from the closed bar because the next open, where it fills, is not yet known.
        quantity = self.account.equity * (self.definition.sizing.percent_equity / 100.0) / bar.close
        if quantity <= 0:
            return
        submit = self.buy if self.definition.side == "long" else self.sell
        self._entry_order_id = submit(symbol=bar.symbol, quantity=quantity).id

    def _place_brackets(self, entry: Trade) -> None:
        is_long = self.definition.side == "long"
        submit = self.sell if is_long else self.buy
        direction = 1.0 if is_long else -1.0

        # The stop goes first: the engine matches in order, so it wins a same-bar tie.
        if self.definition.stop_loss_pct is not None:
            stop = entry.price * (1.0 - direction * self.definition.stop_loss_pct / 100.0)
            order = submit(entry.symbol, entry.quantity, order_type=OrderType.STOP_LOSS, stop_price=stop)
            self._bracket_ids.add(order.id)
        if self.definition.take_profit_pct is not None:
            target = entry.price * (1.0 + direction * self.definition.take_profit_pct / 100.0)
            order = submit(entry.symbol, entry.quantity, order_type=OrderType.TAKE_PROFIT, stop_price=target)
            self._bracket_ids.add(order.id)

    def _cancel_brackets(self) -> None:
        for order_id in self._bracket_ids:
            self.cancel_order(order_id)
        self._bracket_ids.clear()
