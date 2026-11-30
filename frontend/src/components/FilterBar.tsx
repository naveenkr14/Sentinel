import Icon from "./Icon";
import { useRef } from "react";
import type { Decision } from "../lib/api";

export type SortKey = "risk_desc" | "risk_asc" | "time_desc" | "time_asc" | "amount_desc";

interface FilterBarProps {
  search: string;
  onSearch: (v: string) => void;
  decision: Decision | "ALL";
  onDecision: (v: Decision | "ALL") => void;
  sort: SortKey;
  onSort: (v: SortKey) => void;
  totalCount: number;
  filteredCount: number;
}

const DECISION_FILTERS: { value: Decision | "ALL"; label: string }[] = [
  { value: "ALL", label: "All" },
  { value: "BLOCK", label: "Block" },
  { value: "REVIEW", label: "Review" },
  { value: "ALLOW", label: "Allow" },
];

const SORT_OPTIONS: { value: SortKey; label: string }[] = [
  { value: "risk_desc", label: "Highest risk first" },
  { value: "risk_asc", label: "Lowest risk first" },
  { value: "time_desc", label: "Newest first" },
  { value: "time_asc", label: "Oldest first" },
  { value: "amount_desc", label: "Highest amount first" },
];

export default function FilterBar({
  search,
  onSearch,
  decision,
  onDecision,
  sort,
  onSort,
  totalCount,
  filteredCount,
}: FilterBarProps) {
  const searchRef = useRef<HTMLInputElement>(null);

  return (
    <div className="filter-bar" role="search" aria-label="Filter transactions">
      {/* Search */}
      <div className="filter-search">
        <Icon name="search" className="filter-search-icon" size={16} />
        <input
          ref={searchRef}
          type="search"
          placeholder="Search transaction ID, merchant…"
          value={search}
          onChange={(e) => onSearch(e.target.value)}
          aria-label="Search transactions"
        />
        {search && (
          <button
            className="btn-ghost btn-sm"
            onClick={() => { onSearch(""); searchRef.current?.focus(); }}
            aria-label="Clear search"
            style={{ padding: "2px 4px", fontSize: 12 }}
          >
            <Icon name="close" size={15} />
          </button>
        )}
      </div>

      {/* Decision chips */}
      <div className="filter-chips" role="group" aria-label="Filter by decision">
        {DECISION_FILTERS.map(({ value, label }) => (
          <button
            key={value}
            className={`filter-chip ${value !== "ALL" ? value.toLowerCase() : ""} ${decision === value ? "active" : ""}`}
            onClick={() => onDecision(value)}
            aria-pressed={decision === value}
            aria-label={`Show ${label} decisions`}
          >
            {label}
          </button>
        ))}
      </div>

      {/* Count indicator */}
      <div style={{ fontSize: 11, color: "var(--text-muted)", whiteSpace: "nowrap" }}>
        {filteredCount === totalCount
          ? `${totalCount} records`
          : `${filteredCount} of ${totalCount}`}
      </div>

      {/* Sort */}
      <div className="filter-sort">
        <label htmlFor="sort-select" style={{ whiteSpace: "nowrap" }}>Sort by</label>
        <select
          id="sort-select"
          value={sort}
          onChange={(e) => onSort(e.target.value as SortKey)}
          aria-label="Sort transactions"
        >
          {SORT_OPTIONS.map(({ value, label }) => (
            <option key={value} value={value}>{label}</option>
          ))}
        </select>
      </div>
    </div>
  );
}
