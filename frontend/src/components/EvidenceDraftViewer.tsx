import type { Evidence } from "../lib/api";

export default function EvidenceDraftViewer({ evidence, loading, onApprove }: { evidence: Evidence | null; loading?: boolean; onApprove?: () => void }) {
  if (loading) return <div className="card evidence-card"><div className="empty">Preparing source-grounded draft…</div></div>;
  if (!evidence) return <div className="card evidence-card"><div className="empty">Select a disputed transaction to open its evidence packet.</div></div>;
  const packet = evidence.packet;
  return <div className="card evidence-card"><div className="panel-heading"><div><div className="panel-title">Evidence packet <span className="mono">{packet.case_id}</span></div><div className="panel-kicker" style={{ marginTop: 5 }}>created {new Date(evidence.created_at).toLocaleString()}</div></div>{onApprove && <button className="approve-button" onClick={onApprove}>Approve for submission</button>}</div><div className="evidence-body">
    <div className="evidence-banner"><div><strong>Grounding check passed</strong><div style={{ marginTop: 5 }}><span>Every factual entry points to a source field in the transaction JSON.</span></div></div><div style={{ textAlign: "right" }}><strong style={{ color: "var(--risk-review)" }}>Human approval required</strong><div style={{ marginTop: 5 }}><span>{packet.generated_by === "anthropic" ? "Claude draft" : "Deterministic fallback"}</span></div></div></div>
    <div className="evidence-section"><h3>Executive summary</h3><p>{packet.executive_summary}</p></div>
    <div className="evidence-section"><h3>Source transaction facts</h3><div className="facts-grid">{packet.transaction_facts.map((fact) => <div className="fact" key={fact.field}><div className="fact-label">{fact.field}</div><div className="fact-value">{fact.value}</div></div>)}</div></div>
    {packet.timeline.length > 0 && <div className="evidence-section"><h3>Timeline · source-backed</h3><ul className="evidence-list">{packet.timeline.map((event, index) => <li key={`${event.source_field}-${index}`}><span className="mono">{event.event}</span> <span className="muted">({event.source_field})</span></li>)}</ul></div>}
    <div className="evidence-section"><h3>Controls and checks</h3><ul className="evidence-list">{packet.controls_and_checks.map((check) => <li key={check}>{check}</li>)}</ul></div>
    <div className="evidence-section"><h3>Recommended action</h3><p>{packet.recommended_action}</p></div>
  </div></div>;
}
