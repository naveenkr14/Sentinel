import type { Decision } from "../lib/api";

export default function RiskBadge({ decision }: { decision: Decision }) {
  return <span className={`risk-badge ${decision.toLowerCase()}`}><span>●</span>{decision}</span>;
}
