import type { Metrics } from "../lib/api";

function metric(value: number | null) { return value === null ? "—" : value.toFixed(3); }

export default function MetricsPanel({ metrics }: { metrics: Metrics }) {
  const cards = [
    ["Precision", metric(metrics.precision), "positive predictions correct"],
    ["Recall", metric(metrics.recall), "fraud cases captured"],
    ["PR-AUC", metric(metrics.pr_auc), "held-out ranking quality"],
    ["F1 score", metric(metrics.f1), "precision / recall balance"],
  ];
  return <div className="metric-grid">{cards.map(([title, value, note]) => <div className="card metric-card" key={title}><div className="metric-title">{title}</div><div className="metric-value">{value}</div><div className="metric-note">{note}</div></div>)}</div>;
}
