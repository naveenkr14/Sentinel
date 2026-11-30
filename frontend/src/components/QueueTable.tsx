import { displayText } from "../lib/display";
import type { Score } from "../lib/api";
import RiskBadge from "./RiskBadge";

function percent(value: number) { return `${Math.round(value * 100)}%`; }

export default function QueueTable({ rows, onEvidence }: { rows: Score[]; onEvidence: (row: Score) => void }) {
  if (!rows.length) return <div className="empty">No scored transactions in the queue.</div>;
  return <div className="table-wrap">
    <table>
      <thead><tr><th>Transaction</th><th>Merchant</th><th>Amount</th><th>Timestamp</th><th>Risk state</th><th>Probability</th><th>Analyst reason</th><th /></tr></thead>
      <tbody>{rows.map((row) => <tr key={row.transaction_id}>
        <td><span className="transaction-id">{displayText(row.transaction_id)}</span><div className="muted" style={{ marginTop: 5 }}>live score</div></td>
        <td><span className="merchant">{displayText(row.merchant_id)}</span></td>
        <td><span className="amount">${row.amount.toLocaleString(undefined, { minimumFractionDigits: 2 })}</span></td>
        <td><span className="mono">{new Date(row.timestamp).toLocaleString()}</span></td>
        <td><RiskBadge decision={row.decision} /></td>
        <td><div className="probability"><span className="mono">{percent(row.model_probability)}</span><div className="probability-track"><div className="probability-fill" style={{ width: `${Math.max(3, row.model_probability * 100)}%` }} /></div></div></td>
        <td><div className="reason">{displayText(row.reason)}</div></td>
        <td>{row.decision !== "ALLOW" && <button className="row-action" onClick={() => onEvidence(row)}>Draft evidence</button>}</td>
      </tr>)}</tbody>
    </table>
  </div>;
}
