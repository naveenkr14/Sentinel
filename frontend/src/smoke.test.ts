import { describe, expect, it } from "vitest";
import { HUMAN_REVIEW_REQUIRED, RISK_STATES } from "./lib/api";

describe("Sentinel console contract", () => {
  it("uses the three analyst-facing risk states", () => {
    expect(RISK_STATES).toEqual(["ALLOW", "REVIEW", "BLOCK"]);
  });

  it("keeps the dashboard in defense-only mode", () => {
    expect(HUMAN_REVIEW_REQUIRED).toBe(true);
  });
});
