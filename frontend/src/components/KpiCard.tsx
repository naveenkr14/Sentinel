import Icon, { type IconName } from "./Icon";

interface KpiCardProps {
  label: string;
  value: string;
  note?: string;
  tone?: "review" | "block" | "allow";
  icon?: IconName;
}

export default function KpiCard({ label, value, note, tone, icon }: KpiCardProps) {
  return (
    <div className={`card kpi-card${tone ? ` ${tone}` : ""}`}>
      <div className="kpi-card-heading">
        <div className="kpi-label">{label}</div>
        {icon && <Icon name={icon} className="kpi-icon" size={26} />}
      </div>
      <div className="kpi-value">{value}</div>
      {note && <div className="kpi-note">{note}</div>}
    </div>
  );
}
