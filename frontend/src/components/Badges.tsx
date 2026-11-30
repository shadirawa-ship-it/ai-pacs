export function ModalityBadges({ mods }: { mods: string[] }) {
  return (
    <span className="mods">
      {mods.map((m) => (
        <span key={m} className={`mod mod-${m}`}>{m}</span>
      ))}
    </span>
  );
}

export function AIBadge({ status, critical }: { status: string | null; critical?: boolean }) {
  if (!status) return <span className="muted">—</span>;
  if (critical) return <span className="badge critical">AI alert</span>;
  return <span className={`badge ai-${status}`}>{status === "complete" ? "AI draft" : status}</span>;
}

export function ReportBadge({ status }: { status: string | null }) {
  if (!status) return <span className="badge unread">Unread</span>;
  return <span className={`badge rep-${status}`}>{status === "final" ? "Signed" : "Draft"}</span>;
}
