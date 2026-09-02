"""Tests for the cost-sensitive three-state decision layer."""

from app.models.schemas import RuleResult
from app.risk.decision import choose_cost_threshold, decide, expected_cost


def test_expected_cost_weights_false_negatives_more_heavily() -> None:
    """The configured fraud miss cost is larger than a false-positive cost."""

    assert expected_cost([1], [0.1], 0.5) == 25
    assert expected_cost([0], [0.9], 0.5) == 1
    assert expected_cost([0, 1], [0.9, 0.1], 0.5) == 26


def test_threshold_selection_prefers_low_calibration_cost() -> None:
    """A useful threshold is returned from the candidate grid, not a hidden constant."""

    threshold, cost = choose_cost_threshold([0, 0, 1, 1], [0.05, 0.4, 0.7, 0.95])
    assert 0.01 <= threshold <= 0.99
    assert cost == 0
    assert threshold > 0.4


def test_decision_states_are_explainable_and_rule_flags_review() -> None:
    """Model extremes block/allow while a deterministic flag routes to human review."""

    clean = RuleResult()
    flagged = RuleResult(velocity_count=5, velocity_flag=True, flags=["velocity burst"])
    assert decide(0.9, clean, 0.62)[0] == "BLOCK"
    assert decide(0.05, clean, 0.62)[0] == "ALLOW"
    assert decide(0.1, flagged, 0.62) == ("REVIEW", "deterministic signal: velocity burst")
