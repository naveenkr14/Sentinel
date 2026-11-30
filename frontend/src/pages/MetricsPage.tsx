import Icon from "../components/Icon";
import { useEffect, useState } from "react";
import { getMetrics, type Metrics } from "../lib/api";
import ConfusionMatrix from "../components/ConfusionMatrix";
import CostTable from "../components/CostTable";
import MetricsPanel from "../components/MetricsPanel";
import PRCurveChart from "../components/PRCurveChart";
import { SkeletonKpiGrid, SkeletonCard } from "../components/Skeleton";
import KpiCard from "../components/KpiCard";
import { displayText } from "../lib/display";

const emptyMetrics: Metrics = {
  status: "not_trained",
  dataset: "ULB creditcard.csv",
  split: "chronological 70/15/15",
  threshold: null,
  precision: null,
  recall: null,
  f1: null,
  pr_auc: null,
  confusion_matrix: null,
  cost_table: [],
  pr_curve: [],
  roc_auc: null,
  false_positive_rate: null,
  true_positive_rate: null,
  model_version: null,
  feature_contract_version: null,
  training_timestamp: null,
  dataset_row_count: null,
  training_row_count: null,
  validation_row_count: null,
  test_row_count: null,
  decision_thresholds: {},
};

function fmt(v: number | null, digits = 3) {
  return v == null ? "—" : v.toFixed(digits);
}

export default function MetricsPage() {
  const [metrics, setMetrics] = useState(emptyMetrics);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    setLoading(true);
    getMetrics()
      .then(setMetrics)
      .catch((err: Error) => setError(err.message))
      .finally(() => setLoading(false));
  }, []);

  const thresholds = metrics.decision_thresholds ?? {};
  const synthetic = metrics.status === "demo";
  const statusColor =
    error ? "var(--risk-block)" :
    metrics.status === "trained" ? "var(--risk-allow)" :
    "var(--risk-review)";
  const statusLabel =
    error ? "Backend unavailable" :
    metrics.status === "trained" ? "Held-out test set" :
    synthetic ? "Synthetic evaluation" :
    "Training artifact not found";

  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Model Metrics</h1>
          <p className="subtitle">
            Evaluate model performance, decision thresholds, and alert costs.
          </p>
        </div>
        <div className="status-indicator">
          <span className="status-indicator-dot" style={{ background: statusColor }} />
          <span style={{ color: statusColor, fontSize: 12, fontWeight: 500 }}>{statusLabel}</span>
        </div>
      </div>

      {error && (
        <div className="error-panel" role="alert" style={{ marginBottom: 20 }}>
          <Icon name="alert" size={17} />
          {error}
        </div>
      )}

      {/* KPI metrics */}
      {loading ? <SkeletonKpiGrid count={5} /> : <MetricsPanel metrics={metrics} />}

      {/* FPR / TPR row */}
      {!loading && (metrics.false_positive_rate != null || metrics.true_positive_rate != null) && (
        <div className="kpi-grid kpi-grid-2">
          <KpiCard label="False positive rate" value={fmt(metrics.false_positive_rate)} note="Legitimate transactions flagged" icon="paymentReview" />
          <KpiCard label="True positive rate" value={fmt(metrics.true_positive_rate)} note="Fraud cases detected" icon="analyticsUp" />
        </div>
      )}

      {/* Charts + evaluation contract */}
      {loading ? (
        <div className="metrics-layout">
          <SkeletonCard height={320} />
          <SkeletonCard height={320} />
        </div>
      ) : (
        <div className="metrics-layout">
          <PRCurveChart data={metrics.pr_curve} synthetic={synthetic} />
          <div className="card chart-card">
            <div className="panel-heading">
              <div className="panel-heading-left">
                <div className="panel-title">Evaluation Contract</div>
                <div className="panel-subtitle">{synthetic ? "Fixed examples with known outcomes" : "Reproducible data split"}</div>
              </div>
            </div>
            <div style={{ padding: "16px 20px" }}>
              {[
                ["Dataset", displayText(metrics.dataset)],
                ["Scorer", displayText(metrics.model_version ?? "—")],
                ["Evaluation", displayText(metrics.split)],
                ...(synthetic ? [["Scenarios", metrics.dataset_row_count?.toLocaleString() ?? "—"]] : [
                  ["Feature contract", displayText(metrics.feature_contract_version ?? "—")],
                  ["Training timestamp", metrics.training_timestamp ? new Date(metrics.training_timestamp).toLocaleString() : "—"],
                  ["Rows for training, validation, and testing", `${metrics.training_row_count ?? "—"} / ${metrics.validation_row_count ?? "—"} / ${metrics.test_row_count ?? "—"}`],
                ]),
                ["Review threshold", thresholds.review != null ? `${(thresholds.review * 100).toFixed(2)}%` : "—"],
                ["Block threshold", thresholds.block != null ? `${(thresholds.block * 100).toFixed(2)}%` : "—"],
              ].map(([label, value]) => (
                <div className="settings-row" key={label}>
                  <span className="settings-row-label">{label}</span>
                  <span className="settings-row-value mono" style={{ fontSize: 11, maxWidth: 240, textAlign: "right", wordBreak: "break-word" }}>
                    {value}
                  </span>
                </div>
              ))}
              <div style={{ marginTop: 14, padding: "12px", background: "var(--bg-surface-2)", borderRadius: "var(--radius-md)", fontSize: 11, color: "var(--text-muted)", lineHeight: 1.6 }}>
                Missing a fraud case carries 25× the cost of a false alert. {synthetic ? "These figures illustrate the policy on fictional cases." : "Thresholds are selected on validation data and evaluated on held-out test data."}
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Confusion matrix + cost table */}
      {!loading && (
        <div className="metrics-tables">
          <ConfusionMatrix matrix={metrics.confusion_matrix} />
          <CostTable rows={metrics.cost_table} selected={metrics.threshold} synthetic={synthetic} />
        </div>
      )}
    </>
  );
}
