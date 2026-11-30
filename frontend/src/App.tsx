import { useState, useCallback } from "react";
import { MotionConfig, motion } from "motion/react";
import { AuthProvider } from "./auth/AuthContext";
import { useAuth } from "./auth/AuthContext";
import ProtectedRoute from "./auth/ProtectedRoute";
import DashboardPage from "./pages/DashboardPage";
import QueuePage from "./pages/QueuePage";
import MetricsPage from "./pages/MetricsPage";
import EvidencePage from "./pages/EvidencePage";
import SettingsPage from "./pages/SettingsPage";
import { ToastProvider } from "./components/Toast";
import { type Score } from "./lib/api";
import Icon, { type IconName } from "./components/Icon";
import "./styles/theme.css";

type View = "dashboard" | "queue" | "evidence" | "metrics" | "settings";

const NAV: { view: View; icon: IconName; label: string }[] = [
  { view: "dashboard", icon: "dashboard", label: "Dashboard" },
  { view: "queue", icon: "queue", label: "Queue" },
  { view: "evidence", icon: "file", label: "Evidence" },
  { view: "metrics", icon: "metrics", label: "Metrics" },
  { view: "settings", icon: "settings", label: "Settings" },
];

const PAGE_TITLES: Record<View, string> = {
  dashboard: "Dashboard",
  queue: "Transaction Queue",
  evidence: "Evidence Drafts",
  metrics: "Model Metrics",
  settings: "Settings",
};

const pageTransition = {
  initial: { opacity: 1, y: 4 },
  animate: { opacity: 1, y: 0 },
  transition: { duration: 0.2, ease: "easeOut" },
} as const;

function Sidebar({
  view,
  onView,
  reviewCount,
  blockCount,
}: {
  view: View;
  onView: (v: View) => void;
  reviewCount: number;
  blockCount: number;
}) {
  return (
    <nav className="sidebar" aria-label="Primary navigation">
      <div className="sidebar-top">
        <div className="brand">
          <Icon name="shield" size={23} className="brand-mark" />
          <div>
            <div className="brand-name">Sentinel</div>
            <div className="brand-subtitle">Fraud Risk Console</div>
          </div>
        </div>
        <div className="nav">
          {NAV.map(({ view: v, icon, label }) => (
            <button
              key={v}
              className={`nav-button ${view === v ? "active" : ""}`}
              onClick={() => onView(v)}
              aria-current={view === v ? "page" : undefined}
              aria-label={label}
            >
              <Icon name={icon} className="nav-icon" />
              <span>{label}</span>
              {v === "queue" && reviewCount > 0 && (
                <span className="nav-badge" aria-label={`${reviewCount} reviews pending`}>{reviewCount}</span>
              )}
              {v === "evidence" && blockCount > 0 && (
                <span className="nav-badge" style={{ background: "var(--risk-block-bg)", color: "var(--risk-block)", borderColor: "var(--risk-block-border)" }}>
                  {blockCount}
                </span>
              )}
            </button>
          ))}
        </div>
      </div>
      <div className="sidebar-footer">
        <div className="defense-badge" role="status" aria-label="Defense-only mode active">
          <Icon name="shield" size={16} className="defense-badge-icon" />
          <div>
            <strong>Human review required</strong>
            Block decisions are recommendations.
          </div>
        </div>
      </div>
    </nav>
  );
}

export function ConsoleApp() {
  const { user, logout } = useAuth();
  const [view, setView] = useState<View>("dashboard");
  const [evidenceRow, setEvidenceRow] = useState<Score | null>(null);
  const [reviewCount, setReviewCount] = useState(0);
  const [blockCount, setBlockCount] = useState(0);

  const handleEvidenceNav = useCallback((row: Score) => {
    setEvidenceRow(row);
    setView("evidence");
  }, []);

  const handleScore = useCallback((score: Score) => {
    setReviewCount((c) => score.decision === "REVIEW" ? c + 1 : c);
    setBlockCount((c) => score.decision === "BLOCK" ? c + 1 : c);
  }, []);

  const handleLogout = async () => {
    try { await logout(); } catch { /* no-op */ }
  };

  return (
    <div className="app-shell">
      <Sidebar
        view={view}
        onView={setView}
        reviewCount={reviewCount}
        blockCount={blockCount}
      />
      <div className="main-shell">
        {/* Topbar */}
        <header className="topbar" role="banner">
          <div className="breadcrumb">
            <span>Risk operations</span>
            <Icon name="next" size={14} />
            <span className="breadcrumb-current">{PAGE_TITLES[view]}</span>
          </div>

          <div className="topbar-right">
            <span className="review-label" title="Human approval required for all risk actions">
              <Icon name="shield" size={15} /> <span>Human review required</span>
            </span>
            {user && (
              <div className="user-pill">
                <Icon name="user" size={18} />
                <span className="user-pill-name">{user.read_only ? "Public demo" : user.demo ? "Synthetic workspace" : user.username}</span>
                <span className="role-chip" title={`Role: ${user.role}`}>{user.role}</span>
                {!user.preview && (
                  <button
                    className="logout-btn"
                    onClick={() => void handleLogout()}
                    aria-label="Sign out"
                  >
                    <Icon name="logout" size={16} />
                  </button>
                )}
              </div>
            )}
          </div>
        </header>

        {/* Main content */}
        <main className="content" id="main-content">
          <motion.div
              key={view}
              {...pageTransition}
              style={{ minHeight: "100%" }}
            >
              {view === "dashboard" && (
                <DashboardPage onScore={handleScore} onOpenQueue={() => setView("queue")} />
              )}
              {view === "queue" && (
                <QueuePage onEvidence={handleEvidenceNav} />
              )}
              {view === "evidence" && (
                <EvidencePage row={evidenceRow} />
              )}
              {view === "metrics" && <MetricsPage />}
              {view === "settings" && <SettingsPage />}
          </motion.div>
        </main>
      </div>
    </div>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <MotionConfig reducedMotion="user">
        <ToastProvider>
          <ProtectedRoute>
            <ConsoleApp />
          </ProtectedRoute>
        </ToastProvider>
      </MotionConfig>
    </AuthProvider>
  );
}
