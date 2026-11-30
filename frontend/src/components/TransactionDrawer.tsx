import { displayText, fieldLabel } from "../lib/display";
import { useAuth } from "../auth/AuthContext";
import Icon, { type IconName } from "./Icon";
import { useEffect, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import type { TransactionRecord, Score } from "../lib/api";
import { createEvidence } from "../lib/api";
import RiskBadge from "./RiskBadge";
import RiskGauge from "./RiskGauge";
import { useToast } from "./Toast";

interface TransactionDrawerProps {
  record: TransactionRecord | null;
  onClose: () => void;
  onEvidence: (row: Score) => void;
}

function percent(v: number) { return `${(v * 100).toFixed(1)}%`; }

const DIRECTION_ICONS: Record<string, IconName> = {
  increases_risk: "up",
  decreases_risk: "down",
  signal: "info",
};

const DIRECTION_COLORS: Record<string, string> = {
  increases_risk: "var(--risk-block)",
  decreases_risk: "var(--risk-allow)",
  signal: "var(--risk-review)",
};

export default function TransactionDrawer({ record, onClose, onEvidence }: TransactionDrawerProps) {
  const { user } = useAuth();
  const toast = useToast();
  const [generatingEvidence, setGeneratingEvidence] = useState(false);
  const closeRef = useRef<HTMLButtonElement>(null);

  // Focus the close button when drawer opens
  useEffect(() => {
    if (record) {
      setTimeout(() => closeRef.current?.focus(), 80);
    }
  }, [record?.transaction.transaction_id]);

  // Close on Escape
  useEffect(() => {
    const handler = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    if (record) window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [record, onClose]);

  const handleEvidence = async () => {
    if (!record) return;
    setGeneratingEvidence(true);
    try {
      await createEvidence(record.transaction.transaction_id);
      toast("Evidence draft generated", "success");
      onEvidence(record.score);
      onClose();
    } catch (err) {
      toast(err instanceof Error ? err.message : "Evidence generation failed", "error");
    } finally {
      setGeneratingEvidence(false);
    }
  };

  const score = record?.score;
  const txn = record?.transaction;

  return (
    <AnimatePresence>
      {record && (
        <>
          <motion.div
            className="drawer-overlay"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.18 }}
            onClick={onClose}
            aria-hidden="true"
          />
          <motion.aside
            className="drawer"
            role="dialog"
            aria-modal="true"
            aria-label={`Transaction detail: ${displayText(txn?.transaction_id ?? "")}`}
            initial={{ x: "100%" }}
            animate={{ x: 0 }}
            exit={{ x: "100%" }}
            transition={{ type: "spring", damping: 28, stiffness: 260 }}
          >
            {/* Header */}
            <div className="drawer-header">
              <div>
                <div style={{ fontFamily: "var(--mono)", fontSize: 12, color: "var(--text-primary)", fontWeight: 600, letterSpacing: "0.02em" }}>
                  {displayText(txn?.transaction_id ?? "")}
                </div>
                <div style={{ fontSize: 11, color: "var(--text-muted)", marginTop: 3 }}>
                  {displayText(txn?.merchant_id ?? "")} · {new Date(txn?.timestamp ?? "").toLocaleString()}
                </div>
              </div>
              <button
                ref={closeRef}
                className="drawer-close"
                onClick={onClose}
                aria-label="Close transaction detail"
              >
                <Icon name="close" size={20} />
              </button>
            </div>

            {/* Body */}
            <div className="drawer-body">
              {/* Risk Gauge */}
              {score && (
                <RiskGauge
                  score={score.risk_score}
                  decision={score.decision}
                  probability={score.model_probability}
                  blockThreshold={score.threshold}
                  reviewThreshold={score.threshold * 0.5}
                />
              )}

              {/* Decision */}
              <div className="drawer-section">
                <div className="drawer-section-title">Risk Decision</div>
                <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                  {score && <RiskBadge decision={score.decision} size="lg" />}
                  <div style={{ flex: 1, minWidth: 160 }}>
                    <div style={{ fontSize: 11, color: "var(--text-muted)", lineHeight: 1.5 }}>
                      {displayText(score?.reason ?? "")}
                    </div>
                    {score && (
                      <div style={{ marginTop: 6, fontSize: 10, color: "var(--text-muted)" }}>
                        Block threshold: <span style={{ fontFamily: "var(--mono)", color: "var(--text-secondary)" }}>{(score.threshold * 100).toFixed(1)}%</span>
                        {" · "}
                        Model: <span style={{ fontFamily: "var(--mono)", color: "var(--text-secondary)" }}>{displayText(score.model_version ?? "—")}</span>
                      </div>
                    )}
                  </div>
                </div>
              </div>

              {/* Transaction Fields */}
              <div className="drawer-section">
                <div className="drawer-section-title">Transaction Fields</div>
                <div className="facts-grid">
                  {txn && [
                    { label: "Amount", value: `${txn.currency ?? "USD"} ${txn.amount?.toLocaleString(undefined, { minimumFractionDigits: 2 })}` },
                    { label: "Merchant", value: displayText(txn.merchant_id) },
                    { label: "Currency", value: String(txn.currency ?? "USD") },
                    { label: "Disputed", value: txn.is_disputed ? "Yes" : "No" },
                    ...(txn.country ? [{ label: "Country", value: String(txn.country) }] : []),
                    ...(txn.merchant_country ? [{ label: "Merchant Country", value: String(txn.merchant_country) }] : []),
                    ...(txn.mcc ? [{ label: "MCC", value: String(txn.mcc) }] : []),
                    ...(txn.customer_id ? [{ label: "Customer ID", value: String(txn.customer_id) }] : []),
                  ].map(({ label, value }) => (
                    <div className="fact" key={label}>
                      <div className="fact-label">{label}</div>
                      <div className="fact-value mono">{displayText(value)}</div>
                    </div>
                  ))}
                </div>
              </div>

              {/* Rule Signals */}
              {score && (
                <div className="drawer-section">
                  <div className="drawer-section-title">Deterministic Rules</div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: 6, marginBottom: 10 }}>
                    {score.rules.velocity_flag ? (
                      <span className="rule-tag">
                        <Icon name="flash" size={14} /> Velocity spike — {score.rules.velocity_count} transactions
                      </span>
                    ) : (
                      <span className="rule-tag rule-ok"><Icon name="check" size={14} /> Velocity normal</span>
                    )}
                    {score.rules.amount_spike_flag ? (
                      <span className="rule-tag">
                        <Icon name="up" size={14} /> Amount spike — z-score {score.rules.amount_z_score.toFixed(2)}
                      </span>
                    ) : (
                      <span className="rule-tag rule-ok"><Icon name="check" size={14} /> Amount normal</span>
                    )}
                  </div>
                  {score.rules.flags.length > 0 && (
                    <div style={{ fontSize: 11, color: "var(--text-secondary)" }}>
                      Active flags: {score.rules.flags.map(displayText).join(" · ")}
                    </div>
                  )}
                </div>
              )}

              {/* Model Signals */}
              {score && score.top_features.length > 0 && (
                <div className="drawer-section">
                  <div className="drawer-section-title">Model Signals</div>
                  <p style={{ fontSize: 10, color: "var(--text-muted)", marginBottom: 10, lineHeight: 1.5 }}>
                    Signal contributions from LightGBM. Not causal — advisory context only.
                  </p>
                  <div className="contribution-list">
                    {score.top_features.map((feature) => (
                      <div className="contribution-item" key={feature.feature}>
                        <span
                          className="contribution-direction"
                          aria-label={displayText(feature.direction)}
                        >
                          <span style={{ color: DIRECTION_COLORS[feature.direction] }}>
                            <Icon name={DIRECTION_ICONS[feature.direction] ?? "info"} size={16} />
                          </span>
                        </span>
                        <div className="contribution-feature">
                          <div className="contribution-name">{fieldLabel(feature.feature)}</div>
                          <div className="contribution-explanation">{displayText(feature.explanation)}</div>
                        </div>
                        <span
                          className="contribution-value"
                          style={{ color: DIRECTION_COLORS[feature.direction] }}
                        >
                          {typeof feature.value === "number" ? feature.value.toFixed(4) : displayText(feature.value)}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Probability */}
              {score && (
                <div className="drawer-section">
                  <div className="drawer-section-title">Model Probability</div>
                  <div style={{ display: "flex", alignItems: "center", gap: 14 }}>
                    <div style={{ flex: 1 }}>
                      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 11, marginBottom: 6 }}>
                        <span style={{ color: "var(--text-muted)" }}>Fraud probability</span>
                        <span className="mono" style={{ color: "var(--text-primary)", fontWeight: 600 }}>
                          {percent(score.model_probability)}
                        </span>
                      </div>
                      <div className="probability-track" style={{ width: "100%", height: 6 }}>
                        <div
                          className={`probability-fill ${score.decision === "BLOCK" ? "high" : score.decision === "REVIEW" ? "medium" : "low"}`}
                          style={{ width: `${score.model_probability * 100}%` }}
                        />
                      </div>
                      <div style={{ display: "flex", justifyContent: "space-between", fontSize: 9, color: "var(--text-muted)", marginTop: 5 }}>
                        <span>Review: {(score.threshold * 0.5 * 100).toFixed(0)}%</span>
                        <span>Block: {(score.threshold * 100).toFixed(0)}%</span>
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {/* Human Review note */}
              <div className="human-required-banner" style={{ marginTop: 24 }}>
                <Icon name="shield" className="human-required-icon" size={21} />
                <div className="human-required-text">
                  <strong>Human review required</strong>
                  <span>BLOCK is advisory. No account action is taken automatically.</span>
                </div>
              </div>

              {/* Evidence reference */}
              {record?.evidence_reference && (
                <div className="info-panel" style={{ marginTop: 10, fontSize: 11 }}>
                  <Icon name="file" size={16} />
                  Evidence draft exists for this transaction (case&nbsp;
                  <span className="mono">{displayText(record.evidence_reference)}</span>)
                </div>
              )}
            </div>

            {/* Footer */}
            <div className="drawer-footer">
              {user?.read_only && record?.evidence_reference && score && (
                <button className="btn btn-primary" onClick={() => onEvidence(score)}>View evidence draft</button>
              )}
              {!user?.read_only && score?.decision !== "ALLOW" && txn?.is_disputed && (
                <button
                  className="btn btn-primary"
                  onClick={() => void handleEvidence()}
                  disabled={generatingEvidence}
                  aria-busy={generatingEvidence}
                >
                  {generatingEvidence ? "Generating…" : "Generate evidence draft"}
                </button>
              )}
              {!user?.read_only && score?.decision !== "ALLOW" && !txn?.is_disputed && (
                <span style={{ fontSize: 11, color: "var(--text-muted)", alignSelf: "center" }}>
                  Mark transaction as disputed to generate evidence.
                </span>
              )}
              <button className="btn btn-secondary" onClick={onClose} style={{ marginLeft: "auto" }}>
                Close
              </button>
            </div>
          </motion.aside>
        </>
      )}
    </AnimatePresence>
  );
}
