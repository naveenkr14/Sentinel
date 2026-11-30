import Icon from "../components/Icon";
import { useEffect, useState, useCallback, useRef } from "react";
import { motion } from "motion/react";
import { createEvidence, getEvidence, getQueue, getTransaction, type Evidence, type Score, type TransactionRecord } from "../lib/api";
import EvidenceDraftViewer from "../components/EvidenceDraftViewer";
import { SkeletonText } from "../components/Skeleton";
import { useToast } from "../components/Toast";
import RiskBadge from "../components/RiskBadge";
import { useAuth } from "../auth/AuthContext";
import { displayText } from "../lib/display";

export default function EvidencePage({ row }: { row: Score | null }) {
  const toast = useToast();
  const { user } = useAuth();
  const [evidence, setEvidence] = useState<Evidence | null>(null);
  const [record, setRecord] = useState<TransactionRecord | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [queueRows, setQueueRows] = useState<Score[]>([]);
  const [queueLoading, setQueueLoading] = useState(true);
  const [queueError, setQueueError] = useState("");
  const [selectedId, setSelectedId] = useState<string | null>(row?.transaction_id ?? null);
  const requestVersion = useRef(0);

  // Load the queue for the case list
  useEffect(() => {
    let cancelled = false;
    setQueueLoading(true);
    getQueue()
      .then((rows) => {
        if (cancelled) return;
        const cases = rows.filter((item) => item.decision !== "ALLOW" || item.is_disputed);
        setQueueRows(cases);
        if (user?.demo) setSelectedId((selected) => selected ?? cases.find((item) => item.is_disputed)?.transaction_id ?? null);
      })
      .catch(() => { if (!cancelled) setQueueError("Cases could not be loaded."); })
      .finally(() => { if (!cancelled) setQueueLoading(false); });
    return () => { cancelled = true; };
  }, [user?.demo]);

  // When a row is passed from the queue, select it
  useEffect(() => {
    if (row) setSelectedId(row.transaction_id);
  }, [row]);

  // Load transaction + evidence when selection changes
  const loadEvidence = useCallback(async (txnId: string, regenerate = false) => {
    const version = ++requestVersion.current;
    setLoading(true);
    setError("");
    setEvidence(null);
    setRecord(null);
    try {
      const txn = await getTransaction(txnId);
      if (version !== requestVersion.current) return;
      setRecord(txn);
      // Try loading existing evidence first
      if (txn.evidence_reference && !regenerate) {
        try {
          const existing = await getEvidence(txn.evidence_reference);
          if (version === requestVersion.current) setEvidence(existing);
          return;
        } catch {
          // Fall through to generating new
        }
      }
      // Generate new evidence (requires is_disputed)
      if (version !== requestVersion.current || !txn.transaction.is_disputed || user?.read_only) {
        // Show the viewer without evidence — analyst can see the transaction
        return;
      }
      const newEvidence = await createEvidence(txnId);
      if (version !== requestVersion.current) return;
      setEvidence(newEvidence);
      toast("Evidence draft prepared", "success");
    } catch (err) {
      if (version === requestVersion.current) setError(err instanceof Error ? err.message : "Failed to load evidence");
    } finally {
      if (version === requestVersion.current) setLoading(false);
    }
  }, [toast, user?.read_only]);

  useEffect(() => {
    if (selectedId) { void loadEvidence(selectedId); }
    else { setEvidence(null); setRecord(null); setError(""); }
    return () => { requestVersion.current += 1; };
  }, [selectedId, loadEvidence]);

  const nonAllow = queueRows.filter((r) => r.decision !== "ALLOW" || r.is_disputed);

  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Evidence Drafts</h1>
          <p className="subtitle">Source-grounded packets prepared for human reviewer approval.</p>
        </div>
        <span className="review-label">No auto-submission</span>
      </div>

      {(error || queueError) && (
        <div className="error-panel" role="alert" style={{ marginBottom: 16 }}>
          <Icon name="alert" size={17} />
          {error || queueError}
          {selectedId && (
            <button className="btn btn-ghost btn-sm" onClick={() => void loadEvidence(selectedId)} style={{ marginLeft: "auto" }}>
              Retry
            </button>
          )}
        </div>
      )}

      <div className="evidence-layout">
        {/* Case list */}
        <div className="card case-list" role="listbox" aria-label="Transaction cases">
          <div className="panel-heading">
            <div className="panel-heading-left">
              <div className="panel-title">Open Cases</div>
              <div className="panel-subtitle">
                {queueLoading ? "Loading…" : `${nonAllow.length} transactions`}
              </div>
            </div>
          </div>
          {queueLoading ? (
            <div style={{ padding: 16, display: "flex", flexDirection: "column", gap: 10 }}>
              {[1,2,3].map((i) => (
                <div key={i} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                  <SkeletonText width="70%" />
                  <SkeletonText width="50%" height={10} />
                </div>
              ))}
            </div>
          ) : nonAllow.length === 0 ? (
            <div className="empty-state" style={{ padding: "32px 16px" }}>
              <Icon name="folder" className="empty-state-icon" size={28} />
              <div className="empty-state-title">No cases</div>
              <div className="empty-state-message">Review and block decisions appear here.</div>
            </div>
          ) : (
            <div>
              {nonAllow.map((r) => (
                <motion.div
                  key={r.transaction_id}
                  className={`case-item ${selectedId === r.transaction_id ? "selected" : ""}`}
                  role="option"
                  aria-selected={selectedId === r.transaction_id}
                  onClick={() => setSelectedId(r.transaction_id)}
                  onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setSelectedId(r.transaction_id); } }}
                  tabIndex={0}
                  whileHover={{ x: 2 }}
                  transition={{ duration: 0.12 }}
                >
                  <div className="case-item-id">{displayText(r.transaction_id)}</div>
                  <div className="case-item-meta">
                    {displayText(r.merchant_id)} · {r.currency} {r.amount.toFixed(2)}
                  </div>
                  <div className="case-item-footer">
                    <RiskBadge decision={r.decision} />
                    {r.is_disputed && (
                      <span style={{ fontSize: 9, color: "var(--risk-review)", fontWeight: 600 }}><Icon name="warning" size={13} /> Disputed</span>
                    )}
                  </div>
                </motion.div>
              ))}
            </div>
          )}
        </div>

        {/* Evidence viewer */}
        <EvidenceDraftViewer
          evidence={evidence}
          loading={loading}
          record={record}
          onRegenerate={selectedId && !user?.read_only ? () => void loadEvidence(selectedId, true) : undefined}
        />
      </div>
    </>
  );
}
