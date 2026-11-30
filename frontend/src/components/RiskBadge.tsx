import Icon, { type IconName } from "./Icon";
import type { Decision } from "../lib/api";

const ICONS: Record<Decision, IconName> = {
  ALLOW: "check",
  REVIEW: "warning",
  BLOCK: "close",
};

const ARIA_LABELS: Record<Decision, string> = {
  ALLOW: "Risk decision: ALLOW — transaction cleared",
  REVIEW: "Risk decision: REVIEW — requires human analyst attention",
  BLOCK: "Risk decision: BLOCK — flagged as high risk (advisory only)",
};

export default function RiskBadge({
  decision,
  size = "sm",
}: {
  decision: Decision;
  size?: "sm" | "lg";
}) {
  const cls = `risk-badge${size === "lg" ? " risk-badge-lg" : ""} ${decision.toLowerCase()}`;
  return (
    <span
      className={cls}
      role="status"
      aria-label={ARIA_LABELS[decision]}
    >
      <Icon name={ICONS[decision]} size={size === "lg" ? 16 : 13} />
      {decision}
    </span>
  );
}
