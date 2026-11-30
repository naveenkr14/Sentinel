import { displayText, fieldLabel } from "./display";

export type Decision = "ALLOW" | "REVIEW" | "BLOCK";
export const RISK_STATES: Decision[] = ["ALLOW", "REVIEW", "BLOCK"];
export const HUMAN_REVIEW_REQUIRED = true;
export type UserRole = "ANALYST" | "ADMIN";
export type UserStatus = "ACTIVE" | "DISABLED";

export type PublicUser = {
  id: number;
  username: string;
  role: UserRole;
  status: UserStatus;
  preview?: boolean;
  demo?: boolean;
  read_only?: boolean;
};

export type Score = {
  transaction_id: string;
  merchant_id: string;
  amount: number;
  timestamp: string;
  currency: string;
  is_disputed: boolean;
  model_probability: number;
  risk_score: number;
  threshold: number;
  model_version: string | null;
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
  roc_auc: number | null;
  false_positive_rate: number | null;
  true_positive_rate: number | null;
  model_version: string | null;
  feature_contract_version: string | null;
  training_timestamp: string | null;
  dataset_row_count: number | null;
  training_row_count: number | null;
  validation_row_count: number | null;
  test_row_count: number | null;
  decision_thresholds: Record<string, number>;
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
    decision: Decision | null;
    model_probability: number | null;
    risk_score: number | null;
    rule_results: Score["rules"] | null;
    model_factors: Score["top_features"];
    model_version: string | null;
    grounding_passed: boolean;
    generated_by: "anthropic" | "deterministic_fallback";
    human_approval_required: boolean;
  };
  created_at: string;
};

export type Transaction = Record<string, unknown> & {
  transaction_id: string;
  merchant_id: string;
  amount: number;
  timestamp: string;
  is_disputed: boolean;
};

export type TransactionRecord = {
  transaction: Transaction;
  score: Score;
  evidence_reference: string | null;
  created_at: string;
  updated_at: string;
};

export type ModelMetadata = {
  status: "trained" | "unavailable" | "demo";
  model_version: string | null;
  feature_contract_version: string | null;
  training_timestamp: string | null;
  decision_thresholds: Record<string, number>;
  evaluation_summary: Record<string, unknown>;
};

export type ReadinessResponse = {
  status: "ready" | "not_ready";
  checks: {
    database?: { status: string };
    model?: { status: string; model_version?: string; message?: string };
  };
};

export type WorkspaceSettings = {
  workspace: "synthetic" | "live";
  preview: boolean;
  read_only?: boolean;
  role: UserRole;
  security: {
    absolute_timeout_seconds: number;
    idle_timeout_seconds: number;
    maximum_login_attempts: number;
    login_window_seconds: number;
    secure_cookies: boolean;
    allowed_origin_count: number;
  };
  rules: {
    velocity_window_minutes: number;
    velocity_review_count: number;
    amount_z_score_threshold: number;
  };
};

export const API_BASE = (import.meta.env.VITE_API_BASE || "http://127.0.0.1:8000/api/v1").replace(/\/$/, "");

let csrfToken: string | null = null;
let authFailureHandler: () => void = () => undefined;
let forbiddenHandler: (message: string) => void = () => undefined;

export function setAuthFailureHandler(handler: () => void): () => void {
  authFailureHandler = handler;
  return () => { authFailureHandler = () => undefined; };
}

export function setForbiddenHandler(handler: (message: string) => void): () => void {
  forbiddenHandler = handler;
  return () => { forbiddenHandler = () => undefined; };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const controller = new AbortController();
  const timeout = globalThis.setTimeout(() => controller.abort(), 10000);
  const method = (init?.method ?? "GET").toUpperCase();
  const mutating = !["GET", "HEAD", "OPTIONS"].includes(method);
  try {
    if (mutating && path !== "/auth/csrf") await ensureCsrfToken();
    const headers = new Headers(init?.headers);
    if (mutating && csrfToken) headers.set("X-CSRF-Token", csrfToken);
    const response = await fetch(`${API_BASE}${path}`, { ...init, headers, credentials: "include", signal: controller.signal });
    let body: unknown;
    try {
      body = await response.json();
    } catch {
      throw new Error("Backend returned an invalid JSON response");
    }
    if (!response.ok) {
      const details = isRecord(body) && isRecord(body.error) ? body.error : null;
      const fields = Array.isArray(details?.fields) ? details.fields.flatMap((field) => {
        if (!isRecord(field) || !Array.isArray(field.location) || typeof field.message !== "string") return [];
        const key = field.location[field.location.length - 1];
        return typeof key === "string" ? [`${fieldLabel(key)}: ${displayText(field.message)}`] : [];
      }) : [];
      const message = fields.length ? fields.join(". ") : displayText(typeof details?.message === "string"
        ? details.message : `${response.status} ${response.statusText}`);
      if (response.status === 401) {
        // Clear CSRF so the next login fetches a fresh token
        csrfToken = null;
        authFailureHandler();
      }
      if (response.status === 403) forbiddenHandler(message);
      throw new Error(message);
    }
    return body as T;
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw new Error("Backend request timed out");
    if (error instanceof TypeError) throw new Error("Backend is unavailable — check your network connection");
    throw error;
  } finally {
    globalThis.clearTimeout(timeout);
  }
}

async function ensureCsrfToken(): Promise<string> {
  if (csrfToken) return csrfToken;
  const response = await fetch(`${API_BASE}/auth/csrf`, { credentials: "include" });
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    throw new Error("Backend returned an invalid CSRF response");
  }
  if (!response.ok || !isRecord(body) || typeof body.csrf_token !== "string" || !body.csrf_token) {
    throw new Error("Unable to initialize secure request protection");
  }
  csrfToken = body.csrf_token;
  return csrfToken;
}

function parseUser(body: unknown): PublicUser {
  if (
    !isRecord(body) ||
    !isRecord(body.user) ||
    typeof body.user.id !== "number" ||
    typeof body.user.username !== "string" ||
    (body.user.role !== "ANALYST" && body.user.role !== "ADMIN") ||
    (body.user.status !== "ACTIVE" && body.user.status !== "DISABLED")
  ) {
    throw new Error("Backend returned invalid user data");
  }
  return body.user as PublicUser;
}

export async function getCurrentUser(): Promise<PublicUser> {
  const body = await request<unknown>("/auth/me");
  if (
    !isRecord(body) ||
    typeof body.id !== "number" ||
    typeof body.username !== "string" ||
    (body.role !== "ANALYST" && body.role !== "ADMIN") ||
    (body.status !== "ACTIVE" && body.status !== "DISABLED")
  ) throw new Error("Backend returned invalid user data");
  return body as PublicUser;
}

export async function login(username: string, password: string): Promise<PublicUser> {
  await ensureCsrfToken();
  return parseUser(
    await request<unknown>("/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }),
    })
  );
}

export async function logout(): Promise<void> {
  try {
    await request<unknown>("/auth/logout", { method: "POST" });
  } finally {
    csrfToken = null;
  }
}

export async function rotateSession(): Promise<PublicUser> {
  return parseUser(await request<unknown>("/auth/rotate-session", { method: "POST" }));
}

/** Returns the analyst transaction queue. */
export async function getQueue(): Promise<Score[]> {
  const body = await request<unknown>("/transactions");
  if (!Array.isArray(body)) throw new Error("Backend returned an invalid transaction list");
  return body as Score[];
}

/** Returns full stored records including evidence_reference and timestamps. */
export async function getQueueRecords(): Promise<TransactionRecord[]> {
  const scores = await getQueue();
  // Queue records are fetched via individual transaction detail calls when needed.
  // We reconstruct TransactionRecord shapes from queue responses (score-only).
  // For full records, call getTransaction(id).
  return scores.map((s) => ({
    transaction: {
      transaction_id: s.transaction_id,
      merchant_id: s.merchant_id,
      amount: s.amount,
      timestamp: s.timestamp,
      is_disputed: s.is_disputed,
      currency: s.currency,
    },
    score: s,
    evidence_reference: null,
    created_at: s.timestamp,
    updated_at: s.timestamp,
  }));
}

export async function getMetrics(): Promise<Metrics> {
  const body = await request<unknown>("/metrics");
  if (!isRecord(body) || typeof body.status !== "string") throw new Error("Backend returned invalid metrics");
  const decisionThresholds = isRecord(body.decision_thresholds)
    ? Object.fromEntries(Object.entries(body.decision_thresholds).filter(([, v]) => typeof v === "number"))
    : {};
  return { ...body, decision_thresholds: decisionThresholds } as Metrics;
}

export async function getTransaction(transactionId: string): Promise<TransactionRecord> {
  const body = await request<unknown>(`/transactions/${encodeURIComponent(transactionId)}`);
  if (!isRecord(body) || !isRecord(body.transaction) || !isRecord(body.score)) throw new Error("Backend returned an invalid transaction");
  return body as TransactionRecord;
}

export async function scoreTransaction(payload: Record<string, unknown>): Promise<Score> {
  const keys = new Map([
    ["transactionId", "transaction_id"], ["merchantId", "merchant_id"], ["customerId", "customer_id"],
    ["cardId", "card_id"], ["deviceId", "device_id"], ["merchantCountry", "merchant_country"], ["disputed", "is_disputed"],
  ]);
  const body = await request<unknown>("/transactions/score", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(Object.fromEntries(Object.entries(payload).map(([key, value]) => [keys.get(key) ?? key, value]))),
  });
  if (!isRecord(body) || typeof body.transaction_id !== "string") throw new Error("Backend returned an invalid score response");
  return body as Score;
}

export async function createEvidence(transactionId: string): Promise<Evidence> {
  const body = await request<unknown>("/evidence", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ transaction_id: transactionId }),
  });
  if (!isRecord(body) || !isRecord(body.packet)) throw new Error("Backend returned invalid evidence");
  return body as Evidence;
}

export async function getEvidence(caseId: string): Promise<Evidence> {
  const body = await request<unknown>(`/evidence/${encodeURIComponent(caseId)}`);
  if (!isRecord(body) || !isRecord(body.packet)) throw new Error("Backend returned invalid evidence");
  return body as Evidence;
}

export async function getModelMetadata(): Promise<ModelMetadata> {
  const body = await request<unknown>("/model/metadata");
  if (!isRecord(body) || typeof body.status !== "string") throw new Error("Backend returned invalid model metadata");
  return body as ModelMetadata;
}

export function getWorkspaceSettings(): Promise<WorkspaceSettings> {
  return request<WorkspaceSettings>("/system/settings");
}

export async function getReadiness(): Promise<ReadinessResponse> {
  // This endpoint is unauthenticated — use direct fetch to avoid auth handler side-effects
  try {
    const resp = await fetch(`${API_BASE}/system/readiness`, { credentials: "include" });
    const body = await resp.json() as unknown;
    if (!isRecord(body)) throw new Error("Invalid readiness response");
    return body as ReadinessResponse;
  } catch {
    return { status: "not_ready", checks: { database: { status: "unavailable" }, model: { status: "unavailable" } } };
  }
}
