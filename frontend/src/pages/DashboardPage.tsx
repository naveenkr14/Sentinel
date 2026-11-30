import { displayText } from "../lib/display";
import { useAuth } from "../auth/AuthContext";
import { useCallback, useEffect, useState } from "react";
import { getQueue, getModelMetadata, getReadiness, type Score, type ModelMetadata, type ReadinessResponse } from "../lib/api";
import Icon from "../components/Icon";
import KpiCard from "../components/KpiCard";
import RiskBadge from "../components/RiskBadge";
import ScoreTransactionForm from "../components/ScoreTransactionForm";
import { SkeletonKpiGrid, SkeletonText } from "../components/Skeleton";
import { useToast } from "../components/Toast";

interface DashboardProps {
  onScore: (score: Score) => void;
  onOpenQueue: () => void;
}

function SystemStatus({ readiness, meta }: { readiness: ReadinessResponse | null; meta: ModelMetadata | null }) {
  const ready = readiness?.status === "ready";
  const model = readiness?.checks.model;
  const database = readiness?.checks.database;
  const modelAvailable = meta?.status === "trained" || meta?.status === "demo";

  return (
    <section className="card status-panel" aria-labelledby="system-title">
      <div className="panel-heading">
        <h2 className="panel-title" id="system-title">System status</h2>
        {readiness && (
          <span className={`model-status-pill ${ready ? "ready" : "not-ready"}`}>
            <Icon name={ready ? "check" : "warning"} size={15} />
            {ready ? "Ready" : "Not ready"}
          </span>
        )}
      </div>
      <dl className="status-details">
        <div className="settings-row">
          <dt className="settings-row-label">Database</dt>
          <dd>{database ? database.status === "ok" ? "Connected" : "Unavailable" : "Checking…"}</dd>
        </div>
        <div className="settings-row">
          <dt className="settings-row-label">Risk model</dt>
          <dd title={model?.message}>{model ? model.status === "ok" ? "Ready" : "Unavailable" : "Checking…"}</dd>
        </div>
        {modelAvailable && (
          <>
            <div className="settings-row">
              <dt className="settings-row-label">Model version</dt>
              <dd>{displayText(meta.model_version ?? "—")}</dd>
            </div>
            {meta.training_timestamp && (
              <div className="settings-row">
                <dt className="settings-row-label">Trained</dt>
                <dd>{new Date(meta.training_timestamp).toLocaleDateString()}</dd>
              </div>
            )}
            {meta.decision_thresholds.block != null && (
              <div className="settings-row">
                <dt className="settings-row-label">Block threshold</dt>
                <dd>{(meta.decision_thresholds.block * 100).toFixed(1)}%</dd>
              </div>
            )}
          </>
        )}
      </dl>
    </section>
  );
}

export default function DashboardPage({ onScore, onOpenQueue }: DashboardProps) {
  const { user } = useAuth();
  const toast = useToast();
  const [queue, setQueue] = useState<Score[] | null>(null);
  const [meta, setMeta] = useState<ModelMetadata | null>(null);
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    setLoading(true);
    setError("");
    const [transactions, metadata, system] = await Promise.allSettled([getQueue(), getModelMetadata(), getReadiness()]);
    if (transactions.status === "fulfilled") setQueue(transactions.value);
    else setError(transactions.reason instanceof Error ? transactions.reason.message : "Transaction activity is unavailable.");
    if (metadata.status === "fulfilled") setMeta(metadata.value);
    if (system.status === "fulfilled") setReadiness(system.value);
    setLoading(false);
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);

  const total = queue?.length ?? 0;
  const review = queue?.filter((row) => row.decision === "REVIEW").length ?? 0;
  const block = queue?.filter((row) => row.decision === "BLOCK").length ?? 0;
  const allow = queue?.filter((row) => row.decision === "ALLOW").length ?? 0;
  const recent = queue?.slice(0, 6) ?? [];
  const count = (value: number) => queue ? value.toLocaleString() : "—";

  const handleScored = (score: Score) => {
    toast(`Transaction ${displayText(score.transaction_id)} scored: ${score.decision}`, score.decision === "BLOCK" ? "warning" : score.decision === "REVIEW" ? "info" : "success");
    onScore(score);
    void refresh();
  };

  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Dashboard</h1>
          <p className="subtitle">Monitor transaction risk and review scoring activity.</p>
        </div>
        <button className="refresh" onClick={() => void refresh()} disabled={loading} aria-label="Refresh dashboard data">
          <Icon name="refresh" size={16} /> {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {error && (
        <div className="error-panel dashboard-error" role="alert">
          <Icon name="alert" /> {error}
        </div>
      )}

      {loading && !queue ? <SkeletonKpiGrid count={4} /> : (
        <div className="kpi-grid">
          <KpiCard label="Transactions analyzed" value={count(total)} icon="paymentLedger" />
          <KpiCard label="In review" value={count(review)} tone="review" icon="paymentReview" />
          <KpiCard label="Block recommendations" value={count(block)} tone="block" icon="blockRecommendation" />
          <KpiCard label="Allow rate" value={total > 0 ? `${(allow / total * 100).toFixed(1)}%` : "—"} note={queue && total > 0 ? `${allow.toLocaleString()} of ${total.toLocaleString()} transactions` : undefined} tone="allow" icon="approvedPayment" />
        </div>
      )}

      <div className="dashboard-workspace">
        <section className="card dashboard-ledger" aria-labelledby="activity-title">
          <div className="panel-heading">
            <div className="panel-heading-left">
              <h2 className="panel-title" id="activity-title">Recent activity</h2>
              <p className="panel-subtitle">Latest scored transactions</p>
            </div>
            <button className="btn btn-ghost" onClick={onOpenQueue}>
              View queue <Icon name="next" size={16} />
            </button>
          </div>
          {loading && !queue ? (
            <div className="ledger-skeleton" aria-label="Loading transactions" aria-busy="true">
              {[1, 2, 3].map((row) => <SkeletonText key={row} width="100%" />)}
            </div>
          ) : recent.length === 0 ? (
            <div className="empty-state">
              <Icon name={error ? "alert" : "inbox"} className="empty-state-icon" size={30} />
              <div className="empty-state-title">{error ? "Activity unavailable" : "No transactions yet"}</div>
              <div className="empty-state-message">{error ? "Refresh to try loading transactions again." : "Score a transaction to see it here."}</div>
            </div>
          ) : (
            <div className="table-wrap" tabIndex={0} role="region" aria-label="Recent transactions table">
              <table aria-label="Recent transactions">
                <thead><tr>
                  <th>Transaction</th><th>Decision</th><th>Amount</th><th>Probability</th><th>Merchant</th><th>Timestamp</th>
                </tr></thead>
                <tbody>
                  {recent.map((row) => (
                    <tr key={row.transaction_id}>
                      <td><span className="transaction-id mono" title={displayText(row.transaction_id)}>{displayText(row.transaction_id)}</span></td>
                      <td><RiskBadge decision={row.decision} /></td>
                      <td><span className="amount">{row.currency} {row.amount.toLocaleString(undefined, { minimumFractionDigits: 2 })}</span></td>
                      <td><span className="probability-label">{(row.model_probability * 100).toFixed(1)}%</span></td>
                      <td><span className="merchant">{displayText(row.merchant_id)}</span></td>
                      <td><time dateTime={row.timestamp}>{new Date(row.timestamp).toLocaleString()}</time></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <div className="dashboard-rail">
          {!user?.read_only && <section className="card" aria-labelledby="score-title">
            <div className="panel-heading">
              <h2 className="panel-title" id="score-title">Score a transaction</h2>
            </div>
            <div className="dashboard-panel-body">
              <ScoreTransactionForm onScored={handleScored} />
            </div>
          </section>}
          <SystemStatus readiness={readiness} meta={meta} />
        </div>
      </div>
    </>
  );
}
