"""Verify that runtime snapshots preserve existing scoring and reporting contracts."""

import json

import pytest

from app import config, demo
from app.api import routes_metrics, routes_score, routes_system
from app.ml.features import FEATURE_COLUMNS, FEATURE_CONTRACT_VERSION
from app.models.schemas import Transaction
from app.risk.classifier import Classifier, ModelUnavailableError, save_model
from app.risk.runtime import RuntimeModel, ThresholdPair
from test_api import TestModel, transaction_payload


@pytest.fixture
def model_files(tmp_path):
    path = tmp_path / "fixture.pkl"
    sidecar = save_model(
        TestModel(), FEATURE_COLUMNS, path,
        model_version="fixture", dataset="Fictional", training_status="trained",
        metadata={"decision_thresholds": {"review": 0.20, "block": 0.80}},
    )
    report = {
        "status": "trained", "dataset": "Fictional", "split": "fixture",
        "model_version": "fixture", "feature_contract_version": FEATURE_CONTRACT_VERSION,
        "artifact_sha256": sidecar["artifact_sha256"], "threshold": 0.80,
        "decision_thresholds": {"review": 0.20, "block": 0.80},
    }
    return path, report


def test_score_metadata_and_metrics_share_one_startup_snapshot(model_files, tmp_path, monkeypatch):
    artifact, raw_report = model_files
    metrics_path = tmp_path / "metrics.json"
    metrics_path.write_text(json.dumps(raw_report), encoding="utf8")
    runtime = RuntimeModel.load(artifact, metrics_path)
    assert runtime.issues == ()
    assert runtime.selected == runtime.effective == ThresholdPair(0.20, 0.80)
    monkeypatch.setattr(routes_score, "runtime_model", runtime)
    monkeypatch.setattr(routes_metrics, "DEMO_DATA", False)
    monkeypatch.setattr(config, "DEMO_DATA", False)

    metrics_path.write_text('{"decision_thresholds":{"review":0.4,"block":0.99}}', encoding="utf8")
    item = Transaction.model_validate(transaction_payload())
    result = routes_score.score_transaction(item, [])
    metadata = routes_system.model_metadata()
    metrics = routes_metrics.metrics()
    assert result.decision == "BLOCK"
    assert result.model_version == metadata.model_version == metrics.model_version == "fixture"
    assert result.review_threshold == metadata.decision_thresholds["review"] == metrics.decision_thresholds["review"] == 0.20
    assert result.threshold == metadata.decision_thresholds["block"] == metrics.decision_thresholds["block"] == 0.80


@pytest.mark.parametrize("thresholds", [
    None, {"review": 0.9, "block": 0.1}, {"review": float("nan"), "block": float("inf")},
    {"review": False, "block": True}, {"review": -1, "block": 2},
])
def test_missing_or_invalid_sidecar_thresholds_are_diagnosed_without_changing_runtime_cutoffs(model_files, thresholds):
    artifact, report = model_files
    classifier = Classifier.load(artifact)
    classifier.metadata["decision_thresholds"] = thresholds
    runtime = RuntimeModel.from_sources(classifier, report)
    assert runtime.selected is None
    assert runtime.effective == ThresholdPair(0.20, 0.80)
    assert any("sidecar" in issue for issue in runtime.issues)


def test_invalid_legacy_values_use_existing_defaults_and_invalid_order_is_flagged(model_files):
    artifact, report = model_files
    classifier = Classifier.load(artifact)
    nonfinite = RuntimeModel.from_sources(classifier, {
        **report, "decision_thresholds": {"review": float("nan"), "block": float("inf")},
    })
    assert nonfinite.effective == ThresholdPair(config.MODEL_REVIEW_THRESHOLD, config.DEFAULT_MODEL_THRESHOLD)
    assert any("metrics" in issue for issue in nonfinite.issues)
    reversed_order = RuntimeModel.from_sources(classifier, {
        **report, "decision_thresholds": {"review": 0.75, "block": 0.25},
    })
    assert reversed_order.effective == ThresholdPair(0.75, 0.25)
    assert any("ordering" in issue for issue in reversed_order.issues)


def test_legacy_override_and_mismatched_report_identity_are_visible_to_operators(model_files):
    artifact, report = model_files
    classifier = Classifier.load(artifact)
    runtime = RuntimeModel.from_sources(classifier, {
        **report, "model_version": "historical", "artifact_sha256": "some-other-artifact",
        "feature_contract_version": "other", "decision_thresholds": {"review": 0.4, "block": 0.9},
    })
    assert runtime.selected == ThresholdPair(0.20, 0.80)
    assert runtime.effective == ThresholdPair(0.4, 0.9)
    assert runtime.report.model_version == "historical"
    assert runtime.metadata.model_version == "fixture"
    assert any("model_version" in issue for issue in runtime.issues)
    assert any("artifact_sha256" in issue for issue in runtime.issues)
    assert any("feature_contract_version" in issue for issue in runtime.issues)
    assert any("override" in issue for issue in runtime.issues)


def test_incompatible_artifact_fails_closed_and_demo_uses_its_own_model(model_files, tmp_path, monkeypatch):
    artifact, report = model_files
    sidecar = artifact.with_suffix(".metadata.json")
    metadata = json.loads(sidecar.read_text(encoding="utf8"))
    metadata["feature_contract_version"] = "incompatible"
    sidecar.write_text(json.dumps(metadata), encoding="utf8")
    runtime = RuntimeModel.from_sources(Classifier.load(artifact), report)
    assert not runtime.classifier.is_trained
    monkeypatch.setattr(routes_score, "runtime_model", runtime)
    monkeypatch.setattr(routes_system, "init_db", lambda: None)
    monkeypatch.setattr(config, "DEMO_DATA", False)
    assert routes_system.readiness().status_code == 503
    assert routes_system.model_metadata().status == "unavailable"
    item = Transaction.model_validate(transaction_payload())
    with pytest.raises(ModelUnavailableError, match="incompatible feature contract"):
        routes_score.score_transaction(item, [])

    monkeypatch.setattr(config, "DEMO_DATA", True)
    monkeypatch.setattr(routes_metrics, "DEMO_DATA", True)
    assert routes_system.readiness().status_code == 200
    assert routes_system.model_metadata().decision_thresholds == demo.THRESHOLDS
    assert routes_metrics.metrics().decision_thresholds == demo.THRESHOLDS
