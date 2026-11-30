import { displayText, fieldLabel } from "../lib/display";
import Icon from "./Icon";
import type { Evidence, TransactionRecord } from "../lib/api";
import RiskBadge from "./RiskBadge";

interface EvidenceDraftViewerProps {
  evidence: Evidence | null;
  loading?: boolean;
  record?: TransactionRecord | null;
  onRegenerate?: () => void;
}

function VerifiedClaim({ field, value }: { field: string; value: string }) {
  return (
    <div className="claim-row">
      <div style={{ flex: 1 }}>
        <div className="claim-field">{fieldLabel(field)}</div>
        <div className="claim-value">{displayText(value)}</div>
      </div>
      <span className="claim-status verified" aria-label="Verified against source transaction">
        <Icon name="check" size={13} /> Verified
      </span>
    </div>
  );
}

export default function EvidenceDraftViewer({
  evidence,
  loading,
  record,
  onRegenerate,
}: EvidenceDraftViewerProps) {
  if (loading) {
    return (
      <div className="card evidence-card" aria-busy="true" aria-label="Preparing evidence…">
        <div className="panel-heading">
          <div className="panel-heading-left">
            <div className="panel-title">Evidence Packet</div>
            <div className="panel-subtitle">Preparing source-grounded draft…</div>
          </div>
        </div>
        <div className="evidence-body">
          <div className="empty-state">
            <Icon name="loading" className="empty-state-icon spin" size={28} />
            <div className="empty-state-title">Generating evidence draft</div>
            <div className="empty-state-message">
              Validating source grounding and preparing analyst packet…
            </div>
          </div>
        </div>
      </div>
    );
  }

  if (!evidence) {
    return (
      <div className="card evidence-card">
        <div className="panel-heading">
          <div className="panel-heading-left">
            <div className="panel-title">Evidence Packet</div>
            <div className="panel-subtitle">No draft selected</div>
          </div>
        </div>
        <div className="evidence-body">
          {record && !record.transaction.is_disputed ? (
            <div className="info-panel">
              <Icon name="info" size={17} />
              This transaction is not marked as disputed. Evidence generation requires{" "}
              <code>is_disputed: true</code> in the transaction payload.
            </div>
          ) : (
            <div className="empty-state">
              <Icon name="file" className="empty-state-icon" size={28} />
              <div className="empty-state-title">No evidence draft</div>
              <div className="empty-state-message">
                Select a disputed transaction from the case list to generate an evidence packet.
              </div>
            </div>
          )}
        </div>
      </div>
    );
  }

  const packet = evidence.packet;

  return (
    <div className="card evidence-card">
      <div className="panel-heading">
        <div>
          <div className="panel-title">
            Evidence Packet{" "}
            <span className="mono" style={{ fontWeight: 400, fontSize: 11, color: "var(--text-muted)" }}>
              {displayText(packet.case_id)}
            </span>
          </div>
          <div className="panel-subtitle">
            Created {new Date(evidence.created_at).toLocaleString()}
          </div>
        </div>
        <div style={{ display: "flex", gap: 8, alignItems: "center" }}>
          <span
            className={`generated-by-badge ${packet.generated_by === "anthropic" ? "anthropic" : "deterministic"}`}
            title={packet.generated_by === "anthropic" ? "Claude AI draft" : "Deterministic template"}
          >
            {packet.generated_by === "anthropic" ? "Claude" : "Deterministic"}
          </span>
          {onRegenerate && (
            <button className="btn btn-secondary btn-sm" onClick={onRegenerate} aria-label="Regenerate evidence draft">
              <Icon name="refresh" size={15} /> Regenerate
            </button>
          )}
        </div>
      </div>

      <div className="evidence-body">
        {/* Human Approval Required — non-negotiable banner */}
        <div
          className="human-required-banner"
          role="status"
          aria-label="Human approval required before any action"
        >
          <Icon name="shield" className="human-required-icon" size={21} />
          <div className="human-required-text">
            <strong>Human approval required</strong>
            <span>
              This packet is advisory. No dispute or account action is taken automatically.{" "}
              {packet.human_approval_required ? (
                <span style={{ color: "var(--risk-allow)" }}><Icon name="check" size={13} /> Confirmed</span>
              ) : (
                <span style={{ color: "var(--risk-block)" }}><Icon name="warning" size={13} /> Flag missing</span>
              )}
            </span>
          </div>
        </div>

        {/* Grounding status */}
        <div
          className={`evidence-banner ${packet.grounding_passed ? "" : "evidence-banner-warning"}`}
          role="status"
        >
          <div>
            <strong style={{ color: packet.grounding_passed ? "var(--risk-allow)" : "var(--risk-review)" }}>
              <Icon name={packet.grounding_passed ? "check" : "warning"} size={15} />
              {packet.grounding_passed ? "Grounding check passed" : "Grounding check failed"}
            </strong>
            <div style={{ marginTop: 4 }}>
              <span>
                {packet.grounding_passed
                  ? "Every factual entry cites a verified source field from the transaction JSON."
                  : "Some claims require analyst verification — do not use without review."}
              </span>
            </div>
          </div>
          <div style={{ textAlign: "right" }}>
            <span style={{ fontSize: 10, color: "var(--text-muted)" }}>
              Source fields: {packet.source_fields_used.map(fieldLabel).join(", ") || "—"}
            </span>
          </div>
        </div>

        {/* Authoritative risk */}
        <div className="evidence-section">
          <h3>Authoritative Risk Result</h3>
          <div className="facts-grid">
            {[
              { label: "Decision", value: packet.decision ? <RiskBadge decision={packet.decision} /> : "Unavailable" },
              { label: "Risk Score", value: <span className="mono">{packet.risk_score?.toFixed(2) ?? "—"}</span> },
              { label: "Model Probability", value: <span className="mono">{packet.model_probability != null ? `${(packet.model_probability * 100).toFixed(1)}%` : "—"}</span> },
              { label: "Model Version", value: <span className="mono" style={{ fontSize: 10 }}>{displayText(packet.model_version ?? "—")}</span> },
            ].map(({ label, value }) => (
              <div className="fact" key={label}>
                <div className="fact-label">{label}</div>
                <div className="fact-value">{value}</div>
              </div>
            ))}
          </div>
        </div>

        {/* Executive summary */}
        <div className="evidence-section">
          <h3>Executive Summary</h3>
          <p style={{ lineHeight: 1.7 }}>{displayText(packet.executive_summary)}</p>
        </div>

        {/* Transaction facts with source traceability */}
        {packet.transaction_facts.length > 0 && (
          <div className="evidence-section">
            <h3>Source Transaction Facts</h3>
            <div>
              {packet.transaction_facts.map((fact) => (
                <VerifiedClaim key={fact.field} field={fact.field} value={fact.value} />
              ))}
            </div>
          </div>
        )}

        {/* Timeline */}
        {packet.timeline.length > 0 && (
          <div className="evidence-section">
            <h3>Timeline — Source Backed</h3>
            <ul className="evidence-list" aria-label="Evidence timeline">
              {packet.timeline.map((event, idx) => (
                <li key={`${event.source_field}-${idx}`}>
                  <span className="mono">{displayText(event.event)}</span>{" "}
                  <span className="muted" style={{ fontSize: 10 }}>({fieldLabel(event.source_field)})</span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {/* Controls and checks */}
        {packet.controls_and_checks.length > 0 && (
          <div className="evidence-section">
            <h3>Controls and Checks</h3>
            <ul className="evidence-list">
              {packet.controls_and_checks.map((check, i) => (
                <li key={i}>{displayText(check)}</li>
              ))}
            </ul>
          </div>
        )}

        {/* Recommended action */}
        <div className="evidence-section">
          <h3>Recommended Action</h3>
          <p style={{ lineHeight: 1.7 }}>{displayText(packet.recommended_action)}</p>
        </div>
      </div>
    </div>
  );
}
