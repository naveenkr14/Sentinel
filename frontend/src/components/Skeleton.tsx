/** Skeleton loading placeholders — use to fill space while data is loading. */

export function SkeletonText({ width = "100%", height = 12 }: { width?: string | number; height?: number }) {
  return (
    <div
      className="skeleton skeleton-text"
      style={{ width, height }}
      aria-hidden="true"
    />
  );
}

export function SkeletonTitle({ width = "60%" }: { width?: string | number }) {
  return (
    <div
      className="skeleton skeleton-title"
      style={{ width, height: 22 }}
      aria-hidden="true"
    />
  );
}

export function SkeletonCard({ height = 100 }: { height?: number }) {
  return (
    <div
      className="card skeleton"
      style={{ height }}
      aria-hidden="true"
    />
  );
}

export function SkeletonKpiGrid({ count = 4 }: { count?: number }) {
  return (
    <div className={count === 5 ? "kpi-grid kpi-grid-5" : "kpi-grid"} aria-label="Loading metrics…" aria-busy="true">
      {Array.from({ length: count }).map((_, i) => (
        <div key={i} className="card kpi-card">
          <SkeletonText width="60%" height={10} />
          <SkeletonTitle width="40%" />
          <SkeletonText width="70%" height={10} />
        </div>
      ))}
    </div>
  );
}

export function SkeletonTableRows({ rows = 5, cols = 7 }: { rows?: number; cols?: number }) {
  return (
    <>
      {Array.from({ length: rows }).map((_, r) => (
        <tr key={r} aria-hidden="true">
          {Array.from({ length: cols }).map((_, c) => (
            <td key={c} style={{ padding: "14px 16px" }}>
              <SkeletonText width={c === 0 ? "80%" : c === 2 ? "40%" : "60%"} />
            </td>
          ))}
        </tr>
      ))}
    </>
  );
}
