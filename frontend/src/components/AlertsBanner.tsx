import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, BACKGROUND, post, type CriticalAlert } from "../api";

/** Shows unacknowledged AI critical alerts to radiologists, refreshed every 30 s. */
export default function AlertsBanner() {
  const [alerts, setAlerts] = useState<CriticalAlert[]>([]);
  const [open, setOpen] = useState(false);

  const load = useCallback(() => {
    api<CriticalAlert[]>("/api/ai/alerts", { headers: BACKGROUND }).then(setAlerts).catch(() => {});
  }, []);

  useEffect(() => {
    load();
    const t = setInterval(load, 30000);
    window.addEventListener("pacs:alerts-changed", load);
    return () => {
      clearInterval(t);
      window.removeEventListener("pacs:alerts-changed", load);
    };
  }, [load]);

  if (alerts.length === 0) return null;

  async function ack(id: number) {
    await post(`/api/ai/analyses/${id}/acknowledge`).catch(() => {});
    load();
    window.dispatchEvent(new Event("pacs:alerts-changed"));
  }

  return (
    <div className="alerts-banner" role="alert">
      <button className="alerts-toggle" onClick={() => setOpen(!open)}>
        <span className="pulse" aria-hidden />
        {alerts.length} AI critical alert{alerts.length > 1 ? "s" : ""} awaiting review
        <span className="tiny">{open ? "▲" : "▼"}</span>
      </button>
      {open && (
        <ul>
          {alerts.map((a) => (
            <li key={a.analysis_id}>
              <Link to={`/studies/${a.study_id}`} onClick={() => setOpen(false)}>
                <strong>{a.patient_name || "Unknown"}</strong> · {a.description}
              </Link>
              <span className="reason">{a.reason}</span>
              <span className="tiny muted">
                {new Date(a.created_at).toLocaleString()} {a.trigger === "auto" ? "· auto-triage" : ""}
              </span>
              <button className="ghost sm" onClick={() => ack(a.analysis_id)}>Acknowledge</button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
