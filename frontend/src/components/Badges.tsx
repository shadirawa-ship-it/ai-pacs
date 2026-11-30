export function ModalityBadges({ mods }: { mods: string[] }) {
  return (
    <span className="mods">
      {mods.map((m) => (
        <span key={m} className={`mod mod-${m}`}>{m}</span>
      ))}
    </span>
  );
}

export function AIBadge({ status, critical, acknowledged, trigger }: {
  status: string | null; critical?: boolean; acknowledged?: boolean; trigger?: string | null;
}) {
  if (!status) return <span className="muted">—</span>;
  const auto = trigger === "auto" ? <span className="tiny muted" title="Analyzed automatically on arrival"> auto</span> : null;
  if (critical) {
    return (
      <span>
        <span className={`badge ${acknowledged ? "critical-ack" : "critical"}`} title={acknowledged ? "Alert acknowledged" : "Unacknowledged AI critical alert"}>
          AI alert{acknowledged ? " ✓" : ""}
        </span>
        {auto}
      </span>
    );
  }
  return (
    <span>
      <span className={`badge ai-${status}`}>{status === "complete" ? "AI draft" : status}</span>
      {auto}
    </span>
  );
}

export function ReportBadge({ status }: { status: string | null }) {
  if (!status) return <span className="badge unread">Unread</span>;
  return <span className={`badge rep-${status}`}>{status === "final" ? "Signed" : "Draft"}</span>;
}
