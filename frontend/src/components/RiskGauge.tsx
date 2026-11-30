import type { Decision } from "../lib/api";

interface RiskGaugeProps {
  score: number; // 0–100
  decision: Decision;
  probability: number; // 0–1
  blockThreshold?: number; // 0–1
  reviewThreshold?: number; // 0–1
}

const DECISION_COLORS: Record<Decision, string> = {
  ALLOW: "var(--risk-allow)",
  REVIEW: "var(--risk-review)",
  BLOCK: "var(--risk-block)",
};

/**
 * SVG arc gauge — renders score 0–100 on a 220° arc.
 * Arc segments: green (ALLOW), amber (REVIEW), red (BLOCK) zones.
 */
export default function RiskGauge({
  score,
  decision,
  probability,
  blockThreshold = 0.62,
  reviewThreshold = 0.30,
}: RiskGaugeProps) {
  const SIZE = 180;
  const cx = SIZE / 2;
  const cy = SIZE / 2 + 10;
  const R = 72;
  const strokeWidth = 10;
  const TOTAL_ANGLE = 220; // degrees

  function polarToCartesian(cx: number, cy: number, r: number, angleDeg: number) {
    const angleRad = ((angleDeg - 90) * Math.PI) / 180;
    return {
      x: cx + r * Math.cos(angleRad),
      y: cy + r * Math.sin(angleRad),
    };
  }

  function arcPath(startAngle: number, endAngle: number, r: number) {
    const start = polarToCartesian(cx, cy, r, startAngle);
    const end = polarToCartesian(cx, cy, r, endAngle);
    const large = endAngle - startAngle > 180 ? 1 : 0;
    return `M ${start.x} ${start.y} A ${r} ${r} 0 ${large} 1 ${end.x} ${end.y}`;
  }

  // Map 0–1 to 0–220 degrees, starting at -110°
  const START_DEG = -110 + 90; // offset from top = 220° arc starting at -110°

  function valueToDeg(v: number): number {
    return START_DEG + v * TOTAL_ANGLE;
  }

  const reviewDeg = valueToDeg(reviewThreshold);
  const blockDeg = valueToDeg(blockThreshold);
  const startDeg = START_DEG;
  const endDeg = START_DEG + TOTAL_ANGLE;

  // Needle angle based on score 0–100 → 0–1
  const needleValue = Math.max(0, Math.min(100, score)) / 100;
  const needleDeg = START_DEG + needleValue * TOTAL_ANGLE;

  // Needle tip/base points
  const needleTip = polarToCartesian(cx, cy, R - 4, needleDeg);
  const needleBase1 = polarToCartesian(cx, cy, 8, needleDeg - 90);
  const needleBase2 = polarToCartesian(cx, cy, 8, needleDeg + 90);

  const color = DECISION_COLORS[decision];

  return (
    <div className="risk-gauge-wrap" aria-label={`Risk score ${score.toFixed(1)}, decision: ${decision}`}>
      <svg
        className="risk-gauge-svg"
        width={SIZE}
        height={SIZE - 20}
        viewBox={`0 0 ${SIZE} ${SIZE}`}
        aria-hidden="true"
      >
        {/* Track */}
        <path
          d={arcPath(startDeg, endDeg, R)}
          fill="none"
          stroke="var(--bg-surface-alt)"
          strokeWidth={strokeWidth}
          strokeLinecap="round"
        />
        {/* ALLOW zone */}
        <path
          d={arcPath(startDeg, reviewDeg, R)}
          fill="none"
          stroke="var(--risk-allow)"
          strokeWidth={strokeWidth}
          strokeLinecap="butt"
          opacity={0.35}
        />
        {/* REVIEW zone */}
        <path
          d={arcPath(reviewDeg, blockDeg, R)}
          fill="none"
          stroke="var(--risk-review)"
          strokeWidth={strokeWidth}
          strokeLinecap="butt"
          opacity={0.35}
        />
        {/* BLOCK zone */}
        <path
          d={arcPath(blockDeg, endDeg, R)}
          fill="none"
          stroke="var(--risk-block)"
          strokeWidth={strokeWidth}
          strokeLinecap="round"
          opacity={0.35}
        />
        {/* Active fill */}
        <path
          d={arcPath(startDeg, needleDeg, R)}
          fill="none"
          stroke={color}
          strokeWidth={strokeWidth}
          strokeLinecap="round"
          opacity={0.85}
        />

        {/* Needle */}
        <polygon
          points={`${needleTip.x},${needleTip.y} ${needleBase1.x},${needleBase1.y} ${needleBase2.x},${needleBase2.y}`}
          fill={color}
          opacity={0.9}
        />
        <circle cx={cx} cy={cy} r={5} fill={color} />

        {/* Center score text */}
        <text x={cx} y={cy - 14} className="risk-gauge-value" fill={color}>
          {score.toFixed(0)}
        </text>
        <text x={cx} y={cy + 10} className="risk-gauge-label">
          RISK SCORE
        </text>
        <text x={cx} y={cy + 24} style={{ fontSize: 9, textAnchor: "middle", fill: "var(--text-muted)" }}>
          {(probability * 100).toFixed(1)}% probability
        </text>
      </svg>
    </div>
  );
}
