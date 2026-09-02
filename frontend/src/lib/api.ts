export type Decision = "ALLOW" | "REVIEW" | "BLOCK";
export const RISK_STATES: Decision[] = ["ALLOW", "REVIEW", "BLOCK"];
export const HUMAN_REVIEW_REQUIRED = true;

export type Score = {
  transaction_id: string;
  merchant_id: string;
  amount: number;
  model_probability: number;
  threshold: number;
  decision: Decision;
  reason: string;
  rules: { velocity_count: number; amount_z_score: number; velocity_flag: boolean; amount_spike_flag: boolean; flags: string[] };
  top_features: { feature: string; value: number | string; direction: string; explanation: string }[];
  human_review_required: boolean;
};

export type Metrics = {
  status: "trained" | "not_trained" | "demo";
  dataset: string;
  split: string;
  threshold: number | null;
  precision: number | null;
  recall: number | null;
  f1: number | null;
  pr_auc: number | null;
  confusion_matrix: number[][] | null;
  cost_table: { threshold: number; false_positive_cost: number; false_negative_cost: number; total_cost: number }[];
  pr_curve: { recall: number; precision: number }[];
};

export type Evidence = {
  packet: {
    case_id: string;
    disposition: string;
    executive_summary: string;
    transaction_facts: { field: string; value: string }[];
    timeline: { source_field: string; event: string }[];
    controls_and_checks: string[];
    recommended_action: string;
    source_fields_used: string[];
    grounding_passed: boolean;
    generated_by: "anthropic" | "deterministic_fallback";
    human_approval_required: boolean;
  };
  created_at: string;
};

const API_BASE = import.meta.env.VITE_API_BASE ?? "http://localhost:8000";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, init);
  if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
  return response.json() as Promise<T>;
}

export function getQueue(): Promise<Score[]> { return request<Score[]>("/transactions"); }
export function getMetrics(): Promise<Metrics> { return request<Metrics>("/metrics"); }
export function createEvidence(transaction: Record<string, unknown>): Promise<Evidence> {
  return request<Evidence>("/evidence", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ transaction }) });
}
export function getEvidence(caseId: string): Promise<Evidence> { return request<Evidence>(`/evidence/${encodeURIComponent(caseId)}`); }
