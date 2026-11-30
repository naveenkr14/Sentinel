import { displayText } from "../lib/display";
import Icon from "../components/Icon";
import KpiCard from "../components/KpiCard";
import { useCallback, useEffect, useMemo, useState } from "react";
import { motion, AnimatePresence } from "motion/react";
import { getQueue, getTransaction, type Score, type TransactionRecord, type Decision } from "../lib/api";
import FilterBar, { type SortKey } from "../components/FilterBar";
import RiskBadge from "../components/RiskBadge";
import TransactionDrawer from "../components/TransactionDrawer";
import { SkeletonTableRows } from "../components/Skeleton";
import { useToast } from "../components/Toast";

const PAGE_SIZE = 20;

function percent(v: number) {
  return `${(v * 100).toFixed(1)}%`;
}

export default function QueuePage({ onEvidence }: { onEvidence: (row: Score) => void }) {
  const toast = useToast();
  const [rows, setRows] = useState<Score[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  // Filters
  const [search, setSearch] = useState("");
  const [decision, setDecision] = useState<Decision | "ALL">("ALL");
  const [sort, setSort] = useState<SortKey>("time_desc");

  // Pagination
  const [page, setPage] = useState(1);

  // Drawer
  const [drawerRecord, setDrawerRecord] = useState<TransactionRecord | null>(null);
  const [drawerLoading, setDrawerLoading] = useState(false);

  const refresh = useCallback(() => {
    setLoading(true);
    setError("");
    getQueue()
      .then(setRows)
      .catch((err: Error) => { setRows([]); setError(err.message); })
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { refresh(); }, [refresh]);

  // Reset page when filters change
  useEffect(() => setPage(1), [search, decision, sort]);

  // Filter + sort
  const filtered = useMemo(() => {
    let result = rows;
    if (decision !== "ALL") result = result.filter((r) => r.decision === decision);
    if (search) {
      const q = search.trim().toLowerCase();
      result = result.filter((r) =>
        displayText(r.transaction_id).toLowerCase().includes(q) || r.transaction_id.toLowerCase().includes(q) ||
        displayText(r.merchant_id).toLowerCase().includes(q) ||
        displayText(r.reason).toLowerCase().includes(q)
      );
    }
    const sorted = [...result];
    switch (sort) {
      case "risk_desc": sorted.sort((a, b) => b.risk_score - a.risk_score); break;
      case "risk_asc": sorted.sort((a, b) => a.risk_score - b.risk_score); break;
      case "time_desc": sorted.sort((a, b) => new Date(b.timestamp).getTime() - new Date(a.timestamp).getTime()); break;
      case "time_asc": sorted.sort((a, b) => new Date(a.timestamp).getTime() - new Date(b.timestamp).getTime()); break;
      case "amount_desc": sorted.sort((a, b) => b.amount - a.amount); break;
    }
    return sorted;
  }, [rows, search, decision, sort]);

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE));
  const paginated = filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);

  const counts = {
    all: rows.length,
    review: rows.filter((r) => r.decision === "REVIEW").length,
    block: rows.filter((r) => r.decision === "BLOCK").length,
    allow: rows.filter((r) => r.decision === "ALLOW").length,
  };

  const openDrawer = async (row: Score) => {
    setDrawerLoading(true);
    try {
      const record = await getTransaction(row.transaction_id);
      setDrawerRecord(record);
    } catch (err) {
      toast(err instanceof Error ? err.message : "Failed to load transaction", "error");
    } finally {
      setDrawerLoading(false);
    }
  };

  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Transaction Queue</h1>
          <p className="subtitle">Filter scored transactions and inspect the signals behind each decision.</p>
        </div>
        <button className="refresh" onClick={refresh} disabled={loading} aria-label="Refresh queue">
          <Icon name="refresh" size={16} /> {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>

      {error && (
        <div className="error-panel" role="alert" style={{ marginBottom: 20 }}>
          <Icon name="alert" size={17} />
          {error}
          <button className="btn btn-ghost btn-sm" onClick={refresh} style={{ marginLeft: "auto" }}>Retry</button>
        </div>
      )}

      {/* KPIs */}
      <div className="kpi-grid kpi-grid-3">
        <KpiCard label="Transactions scored" value={loading || error ? "—" : String(counts.all)} icon="paymentLedger" />
        <KpiCard label="In review" value={loading || error ? "—" : String(counts.review)} tone="review" icon="paymentReview" />
        <KpiCard label="Block recommendations" value={loading || error ? "—" : String(counts.block)} tone="block" icon="blockRecommendation" />
      </div>

      {/* Table + filters */}
      <div className="card" style={{ overflow: "visible" }}>
        <FilterBar
          search={search}
          onSearch={setSearch}
          decision={decision}
          onDecision={setDecision}
          sort={sort}
          onSort={setSort}
          totalCount={rows.length}
          filteredCount={filtered.length}
        />

        {/* Loading drawer indicator */}
        {drawerLoading && (
          <div style={{ padding: "8px 20px", fontSize: 11, color: "var(--text-muted)", borderBottom: "1px solid var(--border-subtle)" }}>
            Loading transaction detail…
          </div>
        )}

        <div className="table-wrap">
          <table aria-label="Scored transactions queue" aria-busy={loading}>
            <thead>
              <tr>
                <th scope="col">Transaction</th>
                <th scope="col">Merchant</th>
                <th scope="col">Amount</th>
                <th scope="col">Timestamp</th>
                <th scope="col">Decision</th>
                <th scope="col">Probability</th>
                <th scope="col">Signal</th>
                <th scope="col" style={{ width: 90 }}></th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <SkeletonTableRows rows={8} cols={8} />
              ) : paginated.length === 0 ? (
                <tr>
                  <td colSpan={8}>
                    <div className="empty-state">
                      <Icon name={search || decision !== "ALL" ? "search" : "inbox"} className="empty-state-icon" size={28} />
                      <div className="empty-state-title">
                        {search || decision !== "ALL" ? "No results match your filters" : "No scored transactions"}
                      </div>
                      <div className="empty-state-message">
                        {search || decision !== "ALL"
                          ? "Try adjusting your search or filter criteria."
                          : "Use the Score Transaction form on the dashboard to analyze transactions."}
                      </div>
                      {(search || decision !== "ALL") && (
                        <button className="btn btn-secondary" onClick={() => { setSearch(""); setDecision("ALL"); }}>
                          Clear filters
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ) : (
                <AnimatePresence mode="popLayout">
                  {paginated.map((row, i) => (
                    <motion.tr
                      key={row.transaction_id}
                      initial={{ opacity: 0 }}
                      animate={{ opacity: 1 }}
                      exit={{ opacity: 0 }}
                      transition={{ delay: i * 0.02, duration: 0.15 }}
                      onClick={() => void openDrawer(row)}
                      onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); void openDrawer(row); } }}
                      tabIndex={0}
                      aria-label={`Transaction ${displayText(row.transaction_id)}, decision: ${row.decision}`}
                    >
                      <td>
                        <span className="transaction-id">{displayText(row.transaction_id)}</span>
                        <div className="muted" style={{ fontSize: 10, marginTop: 4 }}>
                          {row.is_disputed && <span style={{ color: "var(--risk-review)", marginRight: 6 }}><Icon name="warning" size={13} /> Disputed</span>}
                          {row.model_version && <span>{displayText(row.model_version)}</span>}
                        </div>
                      </td>
                      <td><span className="merchant">{displayText(row.merchant_id)}</span></td>
                      <td>
                        <span className="amount">
                          {row.currency} {row.amount.toLocaleString(undefined, { minimumFractionDigits: 2 })}
                        </span>
                      </td>
                      <td>
                        <span className="mono" style={{ fontSize: 11 }}>
                          {new Date(row.timestamp).toLocaleString()}
                        </span>
                      </td>
                      <td><RiskBadge decision={row.decision} /></td>
                      <td>
                        <div className="probability">
                          <div className="probability-label">{percent(row.model_probability)}</div>
                          <div className="probability-track">
                            <div
                              className={`probability-fill ${row.decision === "BLOCK" ? "high" : row.decision === "REVIEW" ? "medium" : "low"}`}
                              style={{ width: `${Math.max(3, row.model_probability * 100)}%` }}
                            />
                          </div>
                        </div>
                      </td>
                      <td>
                        <div className="reason">{displayText(row.reason)}</div>
                      </td>
                      <td onClick={(e) => e.stopPropagation()}>
                        {row.decision !== "ALLOW" && (
                          <button
                            className="row-action"
                            onClick={() => onEvidence(row)}
                            aria-label={`Open evidence for ${displayText(row.transaction_id)}`}
                          >
                            Evidence <Icon name="next" size={14} />
                          </button>
                        )}
                      </td>
                    </motion.tr>
                  ))}
                </AnimatePresence>
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination */}
        {!loading && filtered.length > PAGE_SIZE && (
          <div className="pagination">
            <span className="pagination-info">
              {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, filtered.length)} of {filtered.length}
            </span>
            <div className="pagination-controls" role="navigation" aria-label="Pagination">
              <button
                className="pagination-btn"
                onClick={() => setPage(1)}
                disabled={page === 1}
                aria-label="First page"
              >«</button>
              <button
                className="pagination-btn"
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={page === 1}
                aria-label="Previous page"
              ><Icon name="left" size={16} /></button>
              {Array.from({ length: Math.min(5, totalPages) }, (_, i) => {
                const start = Math.max(1, Math.min(page - 2, totalPages - 4));
                const p = start + i;
                if (p > totalPages) return null;
                return (
                  <button
                    key={p}
                    className={`pagination-btn ${p === page ? "active" : ""}`}
                    onClick={() => setPage(p)}
                    aria-label={`Page ${p}`}
                    aria-current={p === page ? "page" : undefined}
                  >{p}</button>
                );
              })}
              <button
                className="pagination-btn"
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={page === totalPages}
                aria-label="Next page"
              ><Icon name="next" size={16} /></button>
              <button
                className="pagination-btn"
                onClick={() => setPage(totalPages)}
                disabled={page === totalPages}
                aria-label="Last page"
              >»</button>
            </div>
          </div>
        )}
      </div>

      {/* Transaction Drawer */}
      <TransactionDrawer
        record={drawerRecord}
        onClose={() => setDrawerRecord(null)}
        onEvidence={(row) => { setDrawerRecord(null); onEvidence(row); }}
      />
    </>
  );
}
