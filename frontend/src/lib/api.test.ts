import { afterEach, describe, expect, it, vi } from "vitest";
import { getMetrics, getQueue, login, scoreTransaction, setAuthFailureHandler } from "./api";

afterEach(() => vi.restoreAllMocks());

describe("Sentinel API client", () => {
  it("accepts a successful backend list response", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => [] }));
    await expect(getQueue()).resolves.toEqual([]);
  });

  it("surfaces structured backend errors", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 503, statusText: "Service Unavailable", json: async () => ({ error: { message: "model unavailable" } }) }));
    await expect(getQueue()).rejects.toThrow("model unavailable");
  });

  it("normalizes missing threshold metadata for older backend responses", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: true, json: async () => ({ status: "not_trained", dataset: "ULB creditcard.csv" }) }));
    await expect(getMetrics()).resolves.toMatchObject({ decision_thresholds: {} });
  });

  it("sends credentials and the in-memory CSRF token for login", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ csrf_token: "csrf-test-token" }) })
      .mockResolvedValueOnce({ ok: true, json: async () => ({ user: { id: 1, username: "admin@example.com", role: "ADMIN", status: "ACTIVE" } }) });
    vi.stubGlobal("fetch", fetchMock);
    await expect(login("admin@example.com", "correct-password")).resolves.toMatchObject({ role: "ADMIN" });
    const requestInit = fetchMock.mock.calls[1][1] as RequestInit;
    expect(requestInit.credentials).toBe("include");
    expect(new Headers(requestInit.headers).get("X-CSRF-Token")).toBe("csrf-test-token");
  });

  it("notifies auth state when a backend request returns 401", async () => {
    let cleared = false;
    const removeHandler = setAuthFailureHandler(() => { cleared = true; });
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ ok: false, status: 401, statusText: "Unauthorized", json: async () => ({ error: { message: "Authentication required" } }) }));
    await expect(getQueue()).rejects.toThrow("Authentication required");
    expect(cleared).toBe(true);
    removeHandler();
  });

  it("translates editor fields for the API and labels validation failures", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({ ok: true, json: async () => ({ csrf_token: "test-token" }) })
      .mockResolvedValueOnce({ ok: false, status: 422, json: async () => ({
        error: { message: "Request validation failed", fields: [{ location: ["body", "merchant_id"], message: "Field required" }] },
      }) });
    vi.stubGlobal("fetch", fetchMock);

    await expect(scoreTransaction({ transactionId: "EXAMPLE", disputed: false, V1: 0 })).rejects.toThrow("Merchant: Field required");
    expect(JSON.parse(fetchMock.mock.calls[1][1].body)).toEqual({ transaction_id: "EXAMPLE", is_disputed: false, V1: 0 });
  });
});
