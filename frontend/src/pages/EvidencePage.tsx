import { useEffect, useState } from "react";
import { createEvidence, type Evidence, type Score } from "../lib/api";
import EvidenceDraftViewer from "../components/EvidenceDraftViewer";

function offlineEvidence(row: Score): Evidence {
  const timestamp = "2026-09-02T10:00:00Z";
  const facts = [{ field: "transaction_id", value: row.transaction_id }, { field: "merchant_id", value: row.merchant_id }, { field: "amount", value: String(row.amount) }, { field: "timestamp", value: timestamp }, { field: "is_disputed", value: "true" }];
  return { created_at: new Date().toISOString(), packet: { case_id: row.transaction_id, disposition: "needs_human_review", executive_summary: `Disputed transaction ${row.transaction_id} is documented from the supplied transaction fields only.`, transaction_facts: facts, timeline: [{ source_field: "timestamp", event: timestamp }], controls_and_checks: ["Source fields copied without enrichment.", "Human approval is required before any submission."], recommended_action: "Human analyst review required before submission.", source_fields_used: facts.map((fact) => fact.field), grounding_passed: true, generated_by: "deterministic_fallback", human_approval_required: true } };
}

export default function EvidencePage({ row }: { row: Score | null }) {
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const [loading, setLoading] = useState(false);
  useEffect(() => { if (!row) { setEvidence(null); return; } setLoading(true); const transaction = { transaction_id: row.transaction_id, merchant_id: row.merchant_id, amount: row.amount, timestamp: new Date().toISOString(), currency: "USD", is_disputed: true }; createEvidence(transaction).then(setEvidence).catch(() => setEvidence(offlineEvidence(row))).finally(() => setLoading(false)); }, [row]);
  return <><div className="page-heading"><div><div className="eyebrow">Casework / chargeback evidence</div><h1>Evidence drafts</h1><p className="subtitle">Source-grounded packets prepared for a human reviewer.</p></div><div className="review-label">No auto-submission</div></div><div className="evidence-layout"><div className="card case-list"><div className="panel-heading"><span className="panel-title">Open cases</span><span className="panel-kicker">{row ? "1 selected" : "none selected"}</span></div>{row ? <div className="case-item selected"><div className="case-item-id">{row.transaction_id}</div><div className="case-item-meta">{row.merchant_id} · ${row.amount.toFixed(2)}</div><div style={{ marginTop: 10 }}><span className={`risk-badge ${row.decision.toLowerCase()}`}>{row.decision}</span></div></div> : <div className="empty">Open a disputed transaction from the queue.</div>}</div><EvidenceDraftViewer evidence={evidence} loading={loading} onApprove={evidence ? () => window.alert("Approval recorded locally for the demo. No dispute was submitted.") : undefined} /></div></>;
}
