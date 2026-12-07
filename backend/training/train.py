"""Train, calibrate, threshold, evaluate, and version the real ULB model."""

from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.metrics import brier_score_loss

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.config import (  # noqa: E402
    CACHE_RANDOM_SEED,
    DATA_PATH,
    FALSE_NEGATIVE_COST,
    FALSE_POSITIVE_COST,
    METRICS_MARKDOWN_PATH,
    METRICS_PATH,
    MODEL_VERSION,
    REVIEW_TARGET_RECALL,
    ensure_artifact_dirs,
)
from app.ml.features import FEATURE_COLUMNS, FEATURE_CONTRACT_VERSION, transform_training_frame  # noqa: E402
from app.risk.classifier import save_model  # noqa: E402
from app.risk.decision import choose_decision_thresholds  # noqa: E402
from app.risk.evaluation import evaluate  # noqa: E402
from training.splitting import chronological_split  # noqa: E402
from training.validation import (  # noqa: E402
    DatasetValidationReport,
    TARGET_COLUMN,
    load_validated_dataset,
    validate_dataset_frame,
)


def demo_frame(rows: int = 6000, *, seed: int = CACHE_RANDOM_SEED) -> pd.DataFrame:
    """Generate explicitly labeled local-only data for pipeline smoke tests."""

    rng = np.random.default_rng(seed)
    frame = pd.DataFrame({"Time": np.arange(rows, dtype=float) * 2.0})
    for column in FEATURE_COLUMNS[1:-1]:
        frame[column] = rng.normal(0, 1, rows)
    frame["Amount"] = rng.exponential(65, rows).round(2)
    labels = (rng.random(rows) < 0.04).astype(int)
    fraud_indices = labels == 1
    frame.loc[fraud_indices, "V1"] += 2.8
    frame.loc[fraud_indices, "V2"] -= 2.2
    frame.loc[fraud_indices, "Amount"] += 180
    frame["Class"] = labels
    return frame


def load_frame(
    data_path: Path, use_demo: bool = False, *, seed: int = CACHE_RANDOM_SEED,
) -> tuple[pd.DataFrame, str, DatasetValidationReport]:
    """Load the real CSV or explicitly generate an independent synthetic fixture."""

    if use_demo:
        frame = demo_frame(seed=seed)
        dataset = "local synthetic pipeline fixture"
        return frame, dataset, validate_dataset_frame(frame, source=dataset)
    frame, report = load_validated_dataset(data_path)
    return frame, "ULB creditcard.csv", report


def _fit_model(x_train: pd.DataFrame, y_train: pd.Series, seed: int, jobs: int):
    from lightgbm import LGBMClassifier

    positive = int(y_train.sum())
    negative = int((y_train == 0).sum())
    if positive == 0 or negative == 0:
        raise ValueError("model training requires both fraud and legitimate rows")
    config = {
        "objective": "binary",
        "n_estimators": 1000,
        "learning_rate": 0.03,
        "num_leaves": 31,
        "min_child_samples": 50,
        "reg_alpha": 0.1,
        "reg_lambda": 1.0,
        "colsample_bytree": 0.90,
        "subsample": 0.90,
        "subsample_freq": 1,
        "scale_pos_weight": negative / positive,
        "random_state": seed,
        "n_jobs": jobs,
        "deterministic": True,
        "force_col_wise": True,
        "verbosity": -1,
    }
    model = LGBMClassifier(**config)
    model.fit(x_train, y_train)
    return model, config


def _fit_calibrator(model, x_calibration: pd.DataFrame, y_calibration: pd.Series, raw_validation: np.ndarray, y_validation: pd.Series, seed: int):
    """Use an internal training tail for Platt calibration, then validate its benefit."""

    from sklearn.linear_model import LogisticRegression

    if len(y_calibration) < 20 or y_calibration.nunique() < 2:
        return None, raw_validation, {"used": False, "reason": "insufficient calibration rows or classes"}
    raw_calibration = model.predict_proba(x_calibration)[:, 1]
    calibrator = LogisticRegression(solver="lbfgs", random_state=seed)
    calibrator.fit(raw_calibration.reshape(-1, 1), y_calibration)
    calibrated_validation = calibrator.predict_proba(raw_validation.reshape(-1, 1))[:, 1]
    raw_brier = float(brier_score_loss(y_validation, raw_validation))
    calibrated_brier = float(brier_score_loss(y_validation, calibrated_validation))
    use_calibrator = calibrated_brier + 0.000001 < raw_brier
    return (
        calibrator if use_calibrator else None,
        calibrated_validation if use_calibrator else raw_validation,
        {
            "used": use_calibrator,
            "method": "platt_logistic_regression",
            "calibration_row_count": int(len(y_calibration)),
            "raw_validation_brier_score": round(raw_brier, 8),
            "calibrated_validation_brier_score": round(calibrated_brier, 8),
            "selection": "use only when validation Brier score improves; threshold selection uses the selected probabilities",
        },
    )


def train_and_evaluate(
    frame: pd.DataFrame,
    dataset: str,
    *,
    dataset_report: DatasetValidationReport | None = None,
    seed: int = CACHE_RANDOM_SEED,
    jobs: int = -1,
    output_dir: Path | None = None,
) -> dict[str, object]:
    """Train on chronological data, select thresholds on validation, and evaluate once on test."""

    synthetic = dataset.startswith("local synthetic")
    if synthetic and output_dir is None:
        raise ValueError("synthetic training requires an isolated output directory")
    report = dataset_report or validate_dataset_frame(frame, source=dataset)
    splits = chronological_split(frame, calibration_fraction=0.20)
    train_frame, validation_frame, test_frame = splits.train, splits.validation, splits.test

    model_fit_frame, calibration_frame = splits.model_fit, splits.calibration
    x_fit = transform_training_frame(model_fit_frame)
    y_fit = model_fit_frame[TARGET_COLUMN].astype(int)
    x_calibration = transform_training_frame(calibration_frame)
    y_calibration = calibration_frame[TARGET_COLUMN].astype(int)
    x_validation = transform_training_frame(validation_frame)
    y_validation = validation_frame[TARGET_COLUMN].astype(int)

    model, model_config = _fit_model(x_fit, y_fit, seed, jobs)
    raw_validation = model.predict_proba(x_validation)[:, 1]
    calibrator, validation_probabilities, calibration = _fit_calibrator(
        model, x_calibration, y_calibration, raw_validation, y_validation, seed
    )
    thresholds = choose_decision_thresholds(y_validation, validation_probabilities)
    block_threshold = float(thresholds["block"])
    x_test = transform_training_frame(test_frame)
    y_test = test_frame[TARGET_COLUMN].astype(int)
    test_probabilities = model.predict_proba(x_test)[:, 1]
    if calibrator is not None:
        test_probabilities = calibrator.predict_proba(test_probabilities.reshape(-1, 1))[:, 1]

    validation_metrics = evaluate(
        y_validation,
        validation_probabilities,
        block_threshold,
        dataset,
        "validation",
        decision_thresholds=thresholds,
    )
    test_metrics = evaluate(
        y_test,
        test_probabilities,
        block_threshold,
        dataset,
        "held-out test",
        decision_thresholds=thresholds,
    )
    training_timestamp = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    fraud_counts = {
        "train": int(train_frame["Class"].sum()),
        "validation": int(validation_frame["Class"].sum()),
        "test": int(test_frame["Class"].sum()),
    }
    legitimate_counts = {
        "train": int((train_frame["Class"] == 0).sum()),
        "validation": int((validation_frame["Class"] == 0).sum()),
        "test": int((test_frame["Class"] == 0).sum()),
    }
    partitions = {
        "model_fit": model_fit_frame, "calibration": calibration_frame,
        "validation": validation_frame, "test": test_frame,
    }
    partition_stats = {
        name: {
            "rows": len(partition),
            "fraud": int(partition[TARGET_COLUMN].sum()),
            "time_min": float(partition["Time"].min()),
            "time_max": float(partition["Time"].max()),
            "fraction_of_dataset": len(partition) / len(frame),
        }
        for name, partition in partitions.items()
    }
    stats = list(partition_stats.values())
    strict_time_order = all(left["time_max"] < right["time_min"] for left, right in zip(stats, stats[1:]))
    all_rows_retained = sum(part["rows"] for part in stats) == len(frame)
    if not strict_time_order or not all_rows_retained:
        raise RuntimeError("training split integrity check failed")
    model_version = MODEL_VERSION
    if output_dir is not None:
        model_version += "-synthetic" if synthetic else "-candidate"
    metadata: dict[str, object] = {
        "model_version": model_version,
        "feature_contract_version": FEATURE_CONTRACT_VERSION,
        "training_timestamp": training_timestamp,
        "dataset_identifier": report.dataset_identifier,
        "dataset_row_count": report.row_count,
        "training_row_count": int(len(train_frame)),
        "validation_row_count": int(len(validation_frame)),
        "test_row_count": int(len(test_frame)),
        "model_fit_row_count": int(len(model_fit_frame)),
        "calibration_row_count": int(len(calibration_frame)),
        "fraud_counts": fraud_counts,
        "legitimate_counts": legitimate_counts,
        "random_seed": seed,
        "model_type": "LightGBM LGBMClassifier",
        "lightgbm_config": model_config,
        "class_imbalance_strategy": "scale_pos_weight computed as training legitimate_count / training fraud_count",
        "training_scale_pos_weight": float((y_fit == 0).sum() / max(int(y_fit.sum()), 1)),
        "decision_thresholds": thresholds,
        "threshold_selection": "highest validation threshold meeting the review recall target; block minimizes validation expected cost above review",
        "split_strategy": splits.strategy,
        "split_boundaries": splits.boundaries,
        "split_target_fractions": {"model_fit": 0.56, "calibration": 0.14, "validation": 0.15, "test": 0.15},
        "partitions": partition_stats,
        "partition_verification": {
            "strict_time_order": strict_time_order,
            "canonical_input_overlap": False,  # Strict time order proves this because Time is a model input.
            "all_rows_retained": all_rows_retained,
        },
        "library_versions": {package: version(package) for package in ("lightgbm", "numpy", "pandas", "scikit-learn")},
        "training_configuration": {
            "iteration_selection": "fixed estimator count; no holdout labels passed to fit",
            "review_recall_target": REVIEW_TARGET_RECALL,
            "false_negative_cost": FALSE_NEGATIVE_COST,
            "false_positive_cost": FALSE_POSITIVE_COST,
        },
        "calibration": calibration,
        "dataset_validation": report.to_dict(),
        "validation_metrics": validation_metrics,
        "test_metrics": test_metrics,
    }
    paths = {}
    if output_dir is not None:
        output_dir.mkdir(parents=True, exist_ok=False)
        paths["path"] = output_dir / f"{model_version}.pkl"
    saved_metadata = save_model(
        model,
        FEATURE_COLUMNS,
        model_version=model_version,
        dataset=dataset,
        training_status="synthetic" if synthetic else "trained",
        metadata=metadata,
        calibrator=calibrator,
        **paths,
    )
    result = dict(test_metrics)
    result.update(metadata)
    result.update({
        "status": "demo" if synthetic else "trained",
        "dataset": dataset,
        "split": splits.strategy,
        "threshold": block_threshold,
        "precision": test_metrics["precision"],
        "recall": test_metrics["recall"],
        "f1": test_metrics["f1"],
        "roc_auc": test_metrics["roc_auc"],
        "pr_auc": test_metrics["pr_auc"],
        "confusion_matrix": test_metrics["confusion_matrix"],
        "false_positive_rate": test_metrics["false_positive_rate"],
        "true_positive_rate": test_metrics["true_positive_rate"],
        "fraud_count": test_metrics["fraud_count"],
        "legitimate_count": test_metrics["legitimate_count"],
        "cost_table": test_metrics["cost_table"],
        "pr_curve": test_metrics["pr_curve"],
        "artifact_path": saved_metadata["artifact_path"],
        "artifact_sha256": saved_metadata["artifact_sha256"],
    })
    return result


def write_metrics(metrics: dict[str, object], output_dir: Path | None = None) -> None:
    """Persist machine-readable metrics and a concise reviewer-facing report."""

    if output_dir is None:
        ensure_artifact_dirs()
    json_path = output_dir / "metrics.json" if output_dir else METRICS_PATH
    markdown_path = output_dir / "metrics.md" if output_dir else METRICS_MARKDOWN_PATH
    json_path.write_text(json.dumps(metrics, indent=2, sort_keys=True), encoding="utf-8")
    validation = metrics["validation_metrics"]
    test = metrics["test_metrics"]
    thresholds = metrics["decision_thresholds"]
    report = metrics["dataset_validation"]
    lines = [
        "# Sentinel synthetic pipeline evaluation" if metrics["status"] == "demo" else "# Sentinel real-model evaluation",
        "",
        f"- Model version: **{metrics['model_version']}**",
        f"- Dataset: **{metrics['dataset']}** ({report['row_count']} rows)",
        f"- Duplicate policy: **{report['duplicate_policy']}** ({report['duplicate_rows_after_first']} duplicate rows after first occurrence)",
        f"- Split: **{metrics['split']}**",
        f"- Decision thresholds: review **{thresholds['review']:.4f}**, block **{thresholds['block']:.4f}**",
        "",
        "## Validation metrics",
        "",
        "| ROC-AUC | PR-AUC | Precision | Recall | F1 | FPR | TPR |",
        "|---:|---:|---:|---:|---:|---:|---:|",
        f"| {validation['roc_auc']:.4f} | {validation['pr_auc']:.4f} | {validation['precision']:.4f} | {validation['recall']:.4f} | {validation['f1']:.4f} | {validation['false_positive_rate']:.4f} | {validation['true_positive_rate']:.4f} |",
        "",
        "## Held-out test metrics",
        "",
        "| ROC-AUC | PR-AUC | Precision | Recall | F1 | FPR | TPR |",
        "|---:|---:|---:|---:|---:|---:|---:|",
        f"| {test['roc_auc']:.4f} | {test['pr_auc']:.4f} | {test['precision']:.4f} | {test['recall']:.4f} | {test['f1']:.4f} | {test['false_positive_rate']:.4f} | {test['true_positive_rate']:.4f} |",
        "",
        "Rows in the confusion matrix are actual [legitimate, fraud]; columns are predicted [legitimate, fraud].",
        f"Validation confusion matrix: `{validation['confusion_matrix']}`",
        f"Test confusion matrix: `{test['confusion_matrix']}`",
        "",
        "The model uses `scale_pos_weight = training legitimate count / training fraud count`; threshold selection minimizes the configured validation cost above the review threshold.",
    ]
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", type=Path, default=DATA_PATH)
    parser.add_argument("--seed", type=int, default=CACHE_RANDOM_SEED)
    parser.add_argument("--jobs", type=int, default=-1, help="LightGBM worker threads")
    parser.add_argument("--output-dir", type=Path, help="Write candidate outputs to a new, isolated directory")
    parser.add_argument("--demo", action="store_true", help="Use labeled synthetic data only for pipeline smoke testing")
    args = parser.parse_args()
    if args.demo and args.output_dir is None:
        parser.error("--demo requires --output-dir")
    if args.output_dir is not None and args.output_dir.exists():
        parser.error("--output-dir must be a new directory")
    frame, dataset, report = load_frame(args.data, args.demo, seed=args.seed)
    metrics = train_and_evaluate(
        frame, dataset, dataset_report=report, seed=args.seed, jobs=args.jobs, output_dir=args.output_dir,
    )
    write_metrics(metrics, args.output_dir)
    print(json.dumps(metrics, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
