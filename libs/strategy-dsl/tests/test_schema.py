import copy

import pytest

from strategy_dsl.schema import DslValidationError, parse_definition

VALID = {
    "indicators": [
        {"id": "fast", "type": "EMA", "params": {"period": 12}},
        {"id": "slow", "type": "EMA", "params": {"period": 26}},
        {"id": "macd", "type": "MACD"},
    ],
    "entry": {
        "all": [
            {"left": {"indicator": "fast"}, "op": "crosses_above", "right": {"indicator": "slow"}},
            {"any": [
                {"left": {"indicator": "macd", "output": "histogram"}, "op": "gt", "right": {"value": 0}},
                {"left": {"price": "close"}, "op": "gt", "right": {"indicator": "slow"}},
            ]},
        ]
    },
    "exit": {"left": {"indicator": "fast"}, "op": "crosses_below", "right": {"indicator": "slow"}},
    "stop_loss_pct": 2,
}


def issues_for(mutate):
    raw = copy.deepcopy(VALID)
    mutate(raw)
    with pytest.raises(DslValidationError) as exc:
        parse_definition(raw)
    return {issue.path: issue.message for issue in exc.value.issues}


def test_valid_definition_parses_with_defaults():
    definition = parse_definition(VALID)
    assert definition.side == "long"
    assert definition.sizing.percent_equity == 95.0


def test_reports_all_semantic_issues_at_once():
    def mutate(raw):
        raw["indicators"][0]["type"] = "NOPE"
        raw["indicators"][1]["params"]["period"] = 0
        raw["exit"]["left"]["indicator"] = "ghost"
    issues = issues_for(mutate)
    assert "Unknown indicator 'NOPE'" in issues["indicators.0.type"]
    assert "between" in issues["indicators.1.params.period"]
    assert "ghost" in issues["exit.left.indicator"]


@pytest.mark.parametrize("mutate,path", [
    (lambda r: r["indicators"].append(dict(r["indicators"][0])), "indicators.3.id"),
    (lambda r: r["indicators"][0]["params"].update(period=1.5), "indicators.0.params.period"),
    (lambda r: r["indicators"][0]["params"].update(bogus=1), "indicators.0.params.bogus"),
    (lambda r: r["indicators"][2].update(params={"fast": 30, "slow": 10}), "indicators.2.params"),
    (lambda r: r["entry"]["all"][0].update(left={"indicator": "macd"}), "entry.all.0.left.output"),
    (lambda r: r["entry"]["all"][0].update(left={"indicator": "macd", "output": "x"}), "entry.all.0.left.output"),
    (lambda r: r.update(exit={"left": {"value": 1}, "op": "gt", "right": {"value": 2}}), "exit"),
])
def test_semantic_rejections(mutate, path):
    assert path in issues_for(mutate)


def test_needs_an_exit_path():
    def mutate(raw):
        del raw["exit"], raw["stop_loss_pct"]
    assert any("way out" in message for message in issues_for(mutate).values())


def test_stop_alone_is_a_valid_exit_path():
    raw = copy.deepcopy(VALID)
    del raw["exit"]
    assert parse_definition(raw).exit is None


@pytest.mark.parametrize("mutate", [
    lambda r: r.update(leverage=10),
    lambda r: r.update(sizing={"percent_equity": 150}),
    lambda r: r["exit"].update(right={"value": float("nan")}),  # json.loads accepts NaN
])
def test_rejects_unknown_fields_bad_ranges_and_non_finite_constants(mutate):
    assert issues_for(mutate)


def test_rejects_excessive_nesting():
    rule = {"left": {"price": "close"}, "op": "gt", "right": {"value": 1}}
    for _ in range(6):
        rule = {"all": [rule]}
    raw = {"entry": rule, "stop_loss_pct": 1}
    with pytest.raises(DslValidationError, match="nest"):
        parse_definition(raw)
