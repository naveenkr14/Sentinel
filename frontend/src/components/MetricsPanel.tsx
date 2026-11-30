import type { Metrics } from "../lib/api";
import KpiCard from "./KpiCard";
import type { IconName } from "./Icon";

function metric(value: number | null) { return value === null ? "—" : value.toFixed(3); }

export default function MetricsPanel({ metrics }: { metrics: Metrics }) {
  const cards: [string, string, string, IconName][] = [
    ["Precision", metric(metrics.precision), "Alerts that were correct", "paymentCheck"],
    ["Recall", metric(metrics.recall), "Fraud cases captured", "paymentReview"],
    ["PR-AUC", metric(metrics.pr_auc), "Alert ranking quality", "analyticsUp"],
    ["ROC-AUC", metric(metrics.roc_auc), "Class separation", "modelEvaluation"],
    ["F1 score", metric(metrics.f1), "Precision and recall balance", "metrics"],
  ];
  return (
    <div className="kpi-grid kpi-grid-5">
      {cards.map(([label, value, note, icon]) => <KpiCard key={label} label={label} value={value} note={note} icon={icon} />)}
    </div>
  );
}
