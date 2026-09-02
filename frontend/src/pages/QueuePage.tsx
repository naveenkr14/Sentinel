import { useEffect, useState } from "react";
import { getQueue, type Score } from "../lib/api";
import QueueTable from "../components/QueueTable";

const offlineRows: Score[] = [
  { transaction_id: "txn_8F2A", merchant_id: "mrc_northstar", amount: 42.8, model_probability: .02, threshold: .62, decision: "ALLOW", reason: "model probability 0.02 is below review threshold 0.30", rules: { velocity_count: 1, amount_z_score: 0, velocity_flag: false, amount_spike_flag: false, flags: [] }, top_features: [], human_review_required: true },
  { transaction_id: "txn_51C9", merchant_id: "mrc_northstar", amount: 1840, model_probability: .88, threshold: .62, decision: "BLOCK", reason: "model probability 0.88 exceeds block threshold 0.62", rules: { velocity_count: 1, amount_z_score: 0, velocity_flag: false, amount_spike_flag: false, flags: [] }, top_features: [], human_review_required: true },
  { transaction_id: "txn_2D17", merchant_id: "mrc_helios", amount: 318.4, model_probability: .37, threshold: .62, decision: "REVIEW", reason: "model probability 0.37 exceeds review threshold 0.30", rules: { velocity_count: 1, amount_z_score: 0, velocity_flag: false, amount_spike_flag: false, flags: [] }, top_features: [], human_review_required: true },
  { transaction_id: "txn_A930", merchant_id: "mrc_helios", amount: 76.25, model_probability: .03, threshold: .62, decision: "ALLOW", reason: "model probability 0.03 is below review threshold 0.30", rules: { velocity_count: 1, amount_z_score: 0, velocity_flag: false, amount_spike_flag: false, flags: [] }, top_features: [], human_review_required: true },
];

export default function QueuePage({ onEvidence }: { onEvidence: (row: Score) => void }) {
  const [rows, setRows] = useState<Score[]>(offlineRows);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const refresh = () => { setLoading(true); getQueue().then(setRows).catch(() => setError("API unavailable · showing demo queue")).finally(() => setLoading(false)); };
  useEffect(refresh, []);
  const counts = { all: rows.length, review: rows.filter((row) => row.decision === "REVIEW").length, block: rows.filter((row) => row.decision === "BLOCK").length };
  return <>
    <div className="page-heading"><div><div className="eyebrow">Risk operations / live queue</div><h1>Transaction queue</h1><p className="subtitle">Prioritized scoring for the analyst on duty.</p></div><button className="refresh" onClick={refresh}>{loading ? "Refreshing…" : "↻ Refresh queue"}</button></div>
    <div className="metric-grid"><div className="card metric-card"><div className="metric-title">Scored today</div><div className="metric-value">{counts.all}</div><div className="metric-note">latest evaluation window</div></div><div className="card metric-card"><div className="metric-title">Needs review</div><div className="metric-value" style={{ color: "var(--risk-review)" }}>{counts.review}</div><div className="metric-note">human attention required</div></div><div className="card metric-card"><div className="metric-title">Blocked by model</div><div className="metric-value" style={{ color: "var(--risk-block)" }}>{counts.block}</div><div className="metric-note">no account action taken</div></div><div className="card metric-card"><div className="metric-title">Policy mode</div><div className="metric-value" style={{ fontSize: 18, color: "var(--risk-allow)" }}>DEFENSE ONLY</div><div className="metric-note">analyst approval gates action</div></div></div>
    <div className="card"><div className="panel-heading"><span className="panel-title">Scored transactions</span><span className="panel-kicker">{error || "LightGBM + deterministic rules"}</span></div><QueueTable rows={rows} onEvidence={onEvidence} /></div>
  </>;
}
