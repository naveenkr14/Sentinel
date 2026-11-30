import Icon from "./Icon";
import { useState } from "react";
import { scoreTransaction, type Score } from "../lib/api";

const samples = [
  { label: "Routine transit fare", merchantId: "Harbor Transit", amount: 18.50, country: "US", disputed: false },
  { label: "Cross-border booking", merchantId: "Juniper Travel", amount: 385, country: "CA", disputed: true },
  { label: "Unusual high-value purchase", merchantId: "Northline Audio", amount: 1_450, country: "CA", disputed: true },
];

function sampleJson(index: number) {
  const { label: _label, ...sample } = samples[index];
  return JSON.stringify({
    transactionId: `SAMPLE-${index + 1}`,
    ...sample,
    merchantCountry: "US",
    currency: "USD",
    timestamp: `2026-11-30T16:0${index}:00Z`,
    Time: 57_600 + index * 60,
    ...Object.fromEntries(Array.from({ length: 28 }, (_, i) => [`V${i + 1}`, 0])),
  }, null, 2);
}

function transactionObject(value: string): Record<string, unknown> {
  const parsed: unknown = JSON.parse(value);
  if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("Enter a transaction object.");
  return parsed as Record<string, unknown>;
}

interface ScoreFormProps {
  onScored: (score: Score) => void;
}

export default function ScoreTransactionForm({ onScored }: ScoreFormProps) {
  const [json, setJson] = useState(() => sampleJson(0));
  const [sample, setSample] = useState(0);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  const [parseError, setParseError] = useState("");

  const handleChange = (value: string) => {
    setJson(value);
    try {
      transactionObject(value);
      setParseError("");
    } catch {
      setParseError("Enter a valid JSON object");
    }
  };

  const handleSubmit = async () => {
    setError("");
    let parsed: Record<string, unknown>;
    try {
      parsed = transactionObject(json);
    } catch {
      setError("Invalid JSON — please check the transaction payload.");
      return;
    }
    setLoading(true);
    try {
      const score = await scoreTransaction(parsed);
      onScored(score);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Scoring failed");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="score-form">
      <label className="sample-select">
        Synthetic example
        <select value={sample} onChange={(event) => {
          const index = Number(event.target.value);
          setSample(index);
          handleChange(sampleJson(index));
          setError("");
        }}>
          {samples.map(({ label }, index) => <option key={label} value={index}>{label}</option>)}
        </select>
      </label>
      {error && (
        <div className="error-panel" role="alert">
          <Icon name="alert" size={17} />
          {error}
        </div>
      )}
      <div>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
          <label htmlFor="txn-json" style={{ fontSize: 10, color: "var(--text-muted)", letterSpacing: "0.08em", textTransform: "uppercase", fontWeight: 600 }}>
            Transaction JSON
          </label>
          {parseError && (
            <span style={{ fontSize: 10, color: "var(--risk-review)" }}>{parseError}</span>
          )}
        </div>
        <textarea
          id="txn-json"
          value={json}
          onChange={(e) => handleChange(e.target.value)}
          spellCheck={false}
          aria-label="Transaction JSON payload"
          aria-invalid={parseError !== ""}
        />
      </div>
      <div className="score-actions">
        <button
          className="btn btn-primary"
          onClick={() => void handleSubmit()}
          disabled={loading || parseError !== ""}
          aria-busy={loading}
        >
          {loading ? "Scoring…" : "Score transaction"}
        </button>
        <button
          className="btn btn-ghost btn-sm"
          onClick={() => {
            handleChange(sampleJson(sample));
            setError("");
          }}
        >
          Reset example
        </button>
      </div>
    </div>
  );
}
