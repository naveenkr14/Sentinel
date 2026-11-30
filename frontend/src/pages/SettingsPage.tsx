import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import Icon, { type IconName } from "../components/Icon";
import { SkeletonText } from "../components/Skeleton";
import { getModelMetadata, getReadiness, getWorkspaceSettings, type ModelMetadata, type ReadinessResponse, type WorkspaceSettings } from "../lib/api";
import { displayText } from "../lib/display";

type Detail = [label: string, value: ReactNode];

function SettingsPanel({ title, icon, details, loading }: { title: string; icon: IconName; details: Detail[]; loading: boolean }) {
  return (
    <section className="card">
      <div className="panel-heading">
        <h2 className="panel-title">{title}</h2>
        <Icon name={icon} size={22} className="settings-icon" />
      </div>
      <dl className="settings-details">
        {details.map(([label, value]) => (
          <div className="settings-row" key={label}>
            <dt className="settings-row-label">{label}</dt>
            <dd>{loading ? <SkeletonText width={74} /> : value ?? "Unavailable"}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
function duration(seconds: number) {
  const unit = seconds % 3600 === 0 ? "hour" : seconds % 60 === 0 ? "minute" : "second";
  const value = seconds / (unit === "hour" ? 3600 : unit === "minute" ? 60 : 1);
  return new Intl.NumberFormat(undefined, { style: "unit", unit, unitDisplay: "long" }).format(value);
}

export default function SettingsPage() {
  const [settings, setSettings] = useState<WorkspaceSettings | null>(null);
  const [model, setModel] = useState<ModelMetadata | null>(null);
  const [readiness, setReadiness] = useState<ReadinessResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [updated, setUpdated] = useState<Date | null>(null);
  const [error, setError] = useState("");
  const requestVersion = useRef(0);

  const refresh = useCallback(async () => {
    const version = ++requestVersion.current;
    setLoading(true);
    const [workspace, metadata, health] = await Promise.allSettled([getWorkspaceSettings(), getModelMetadata(), getReadiness()]);
    if (version !== requestVersion.current) return;
    if (workspace.status === "fulfilled") {
      setSettings(workspace.value);
      setUpdated(new Date());
    }
    if (metadata.status === "fulfilled") setModel(metadata.value);
    if (health.status === "fulfilled") setReadiness(health.value);
    setError(workspace.status === "rejected" || metadata.status === "rejected" || health.status === "rejected"
      ? "Some settings could not be refreshed. Showing the last available values."
      : "");
    setLoading(false);
  }, []);

  useEffect(() => {
    void refresh();
    const interval = window.setInterval(() => { if (!document.hidden) void refresh(); }, 30_000);
    return () => {
      requestVersion.current += 1;
      window.clearInterval(interval);
    };
  }, [refresh]);

  const initialLoad = loading && !updated && !readiness && !model;
  const security = settings?.security;
  const rules = settings?.rules;
  const thresholds = model?.decision_thresholds;
  const ready = readiness?.status === "ready";
  const percentage = (value?: number) => value != null ? (value * 100).toFixed(2) + "%" : undefined;

  return (
    <>
      <div className="page-heading">
        <div>
          <h1>Settings</h1>
          <p className="subtitle">Current workspace access, scoring policy, and system health.</p>
        </div>
        <button className="refresh" onClick={() => void refresh()} disabled={loading}>
          <Icon name="refresh" size={16} /> {loading ? "Refreshing…" : "Refresh"}
        </button>
      </div>
      <div className="settings-status" role="status">
        {readiness && (
          <span className={"model-status-pill " + (ready ? "ready" : "not-ready")}>
            <Icon name={ready ? "check" : "warning"} size={15} /> {ready ? "Ready" : "Not ready"}
          </span>
        )}
        {updated && <span>Checked {updated.toLocaleTimeString()} · Refreshes every 30 seconds</span>}
      </div>
      {error && <div className="error-panel dashboard-error" role="alert"><Icon name="alert" />{error}</div>}

      <div className="settings-grid" aria-busy={loading}>
        <SettingsPanel title="Workspace" icon="settings" loading={initialLoad} details={[
          ["Data source", settings && (settings.workspace === "synthetic" ? "Synthetic payment scenarios" : "Live transactions")],
          ["Database", readiness && (readiness.checks.database?.status === "ok" ? "Connected" : "Unavailable")],
          ["Access mode", settings && (settings.read_only ? "Read-only public demo" : settings.preview ? "Local preview" : "Authenticated session")],
          ["Current role", settings && (settings.role === "ADMIN" ? "Administrator" : "Analyst")],
        ]} />
        <SettingsPanel title="Scoring and review" icon="modelEvaluation" loading={initialLoad} details={[
          ["Scorer", model?.model_version ? displayText(model.model_version) : undefined],
          ["Scoring mode", model && (model.status === "demo" ? "Synthetic scenario baseline" : model.status === "trained" ? "Trained model" : "Unavailable")],
          ["Review threshold", percentage(thresholds?.review)],
          ["Block threshold", percentage(thresholds?.block)],
          ...(model?.training_timestamp ? [["Trained", new Date(model.training_timestamp).toLocaleString()] as Detail] : []),
        ]} />
        <SettingsPanel title="Session security" icon="shield" loading={initialLoad} details={[
          ["Session lifetime", security && duration(security.absolute_timeout_seconds)],
          ["Idle timeout", security && duration(security.idle_timeout_seconds)],
          ["Login rate limit", security && (security.maximum_login_attempts + " attempts per " + duration(security.login_window_seconds))],
          ["Secure cookies", security && (security.secure_cookies ? "Enabled" : "Disabled")],
          ["Allowed browser origins", security?.allowed_origin_count],
        ]} />
        <SettingsPanel title="Signal rules" icon="paymentReview" loading={initialLoad} details={[
          ["Merchant activity window", rules && duration(rules.velocity_window_minutes * 60)],
          ["Review activity count", rules && (rules.velocity_review_count + " transactions")],
          ["Unusual amount threshold", rules && (rules.amount_z_score_threshold + " standard deviations")],
        ]} />
      </div>
    </>
  );
}
