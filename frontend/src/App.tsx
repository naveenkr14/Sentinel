import { useState } from "react";
import type { Score } from "./lib/api";
import QueuePage from "./pages/QueuePage";
import MetricsPage from "./pages/MetricsPage";
import EvidencePage from "./pages/EvidencePage";
import SettingsPage from "./pages/SettingsPage";

type View = "queue" | "metrics" | "evidence" | "settings";

const navItems: { id: View; label: string; icon: string }[] = [
  { id: "queue", label: "Queue", icon: "▤" },
  { id: "metrics", label: "Metrics", icon: "⌁" },
  { id: "evidence", label: "Evidence drafts", icon: "▱" },
  { id: "settings", label: "Settings", icon: "⚙" },
];

export default function App() {
  const [view, setView] = useState<View>("queue");
  const [selected, setSelected] = useState<Score | null>(null);
  const openEvidence = (row: Score) => { setSelected(row); setView("evidence"); };
  const title = navItems.find((item) => item.id === view)?.label ?? "Queue";
  return <div className="app-shell">
    <aside className="sidebar"><div className="brand"><div className="brand-mark" /><div><div className="brand-name">sentinel</div><div className="brand-subtitle">trust console</div></div></div><div className="nav-label">Workspace</div><nav className="nav">{navItems.map((item) => <button key={item.id} className={`nav-button ${view === item.id ? "active" : ""}`} onClick={() => setView(item.id)}><span className="nav-icon">{item.icon}</span>{item.label}</button>)}</nav><div className="sidebar-foot"><strong>Defense-only system</strong><br />Risk decisions surface to an analyst. No account is auto-blocked and no dispute is auto-submitted.</div></aside>
    <main className="main-shell"><header className="topbar"><div className="crumb">Sentinel <span className="muted">/</span> <strong>{title}</strong></div><div className="status-strip"><span className="status-pill"><span className="status-dot" />Model: LightGBM v0.1 · calibrated threshold</span><span className="review-label">Human review required</span></div></header><section className="content">{view === "queue" && <QueuePage onEvidence={openEvidence} />}{view === "metrics" && <MetricsPage />}{view === "evidence" && <EvidencePage row={selected} />}{view === "settings" && <SettingsPage />}</section></main>
  </div>;
}
