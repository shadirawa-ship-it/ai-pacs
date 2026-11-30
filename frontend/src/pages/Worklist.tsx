import { useCallback, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { ageFrom, api, BACKGROUND, fmtDate, type StudySummary } from "../api";
import { AIBadge, ModalityBadges, ReportBadge } from "../components/Badges";

const MODALITIES = ["CT", "MR", "US", "CR", "DX", "XA", "RF", "MG", "NM", "PT"];

function toDicomDate(d: string) {
  return d.replaceAll("-", "");
}

export default function Worklist() {
  const nav = useNavigate();
  const [filters, setFilters] = useState({ patient_name: "", patient_id: "", accession: "", description: "", date_from: "", date_to: "" });
  const [mods, setMods] = useState<string[]>([]);
  const [priority, setPriority] = useState(() => localStorage.getItem("wl.priority") === "1");
  const [auto, setAuto] = useState(true);
  const [studies, setStudies] = useState<StudySummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const search = useCallback(async (quiet = false) => {
    if (!quiet) setLoading(true);
    setError("");
    const q = new URLSearchParams();
    Object.entries(filters).forEach(([k, v]) => v && q.set(k, k.startsWith("date") ? toDicomDate(v) : v));
    if (mods.length) q.set("modality", mods.join(","));
    q.set("limit", "200");
    if (priority) q.set("sort", "priority");
    try {
      setStudies(await api<StudySummary[]>(`/api/studies?${q}`, quiet ? { headers: BACKGROUND } : {}));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setLoading(false);
    }
  }, [filters, mods, priority]);

  useEffect(() => {
    search();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mods, priority]);

  useEffect(() => {
    if (!auto) return;
    const t = setInterval(() => search(true), 30000);
    return () => clearInterval(t);
  }, [auto, search]);

  const togglePriority = () => {
    const v = !priority;
    setPriority(v);
    try {
      localStorage.setItem("wl.priority", v ? "1" : "0");
    } catch {
      /* storage unavailable */
    }
  };

  const set = (k: keyof typeof filters) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setFilters({ ...filters, [k]: e.target.value });

  const quickDate = (days: number) => {
    const d = new Date();
    d.setDate(d.getDate() - days);
    setFilters({ ...filters, date_from: d.toISOString().slice(0, 10), date_to: "" });
  };

  return (
    <div className="page">
      <form
        className="card filters"
        onSubmit={(e) => {
          e.preventDefault();
          search();
        }}
      >
        <input placeholder="Patient name" value={filters.patient_name} onChange={set("patient_name")} />
        <input placeholder="Patient ID / MRN" value={filters.patient_id} onChange={set("patient_id")} />
        <input placeholder="Accession #" value={filters.accession} onChange={set("accession")} />
        <input placeholder="Study description" value={filters.description} onChange={set("description")} />
        <label className="inline">From <input type="date" value={filters.date_from} onChange={set("date_from")} /></label>
        <label className="inline">To <input type="date" value={filters.date_to} onChange={set("date_to")} /></label>
        <div className="quick">
          <button type="button" className="ghost sm" onClick={() => quickDate(0)}>Today</button>
          <button type="button" className="ghost sm" onClick={() => quickDate(7)}>7 days</button>
          <button type="button" className="ghost sm" onClick={() => setFilters({ ...filters, date_from: "", date_to: "" })}>Any date</button>
        </div>
        <button type="submit">Search</button>
        <label className="inline toggle" title="Unacknowledged AI critical alerts first, then unsigned studies">
          <input type="checkbox" checked={priority} onChange={togglePriority} /> Critical first
        </label>
        <label className="inline toggle" title="Refresh every 30 seconds">
          <input type="checkbox" checked={auto} onChange={() => setAuto(!auto)} /> Auto-refresh
        </label>
        <div className="modchips">
          {MODALITIES.map((m) => (
            <button
              type="button"
              key={m}
              className={`chip ${mods.includes(m) ? "on" : ""}`}
              onClick={() => setMods(mods.includes(m) ? mods.filter((x) => x !== m) : [...mods, m])}
            >
              {m}
            </button>
          ))}
        </div>
      </form>

      {error && <div className="error">{error}</div>}
      <div className="card table-wrap">
        <table className="worklist">
          <thead>
            <tr>
              <th>Patient</th>
              <th>ID</th>
              <th>Age/Sex</th>
              <th>Date</th>
              <th>Modality</th>
              <th>Description</th>
              <th>Accession</th>
              <th className="num">Images</th>
              <th>AI</th>
              <th>Report</th>
            </tr>
          </thead>
          <tbody>
            {studies.map((s) => (
              <tr key={s.id} onClick={() => nav(`/studies/${s.id}`)} className={s.ai_critical && !s.ai_alert_acknowledged ? "critical-row" : ""}>
                <td className="strong">{s.patient_name || "—"}</td>
                <td>{s.patient_id}</td>
                <td>{ageFrom(s.patient_birth_date, s.study_date)} {s.patient_sex}</td>
                <td>{fmtDate(s.study_date)}</td>
                <td><ModalityBadges mods={s.modalities} /></td>
                <td>{s.description}</td>
                <td>{s.accession}</td>
                <td className="num">{s.instance_count}</td>
                <td><AIBadge status={s.ai_status} critical={s.ai_critical} acknowledged={s.ai_alert_acknowledged} trigger={s.ai_trigger} /></td>
                <td><ReportBadge status={s.report_status} /></td>
              </tr>
            ))}
            {!loading && studies.length === 0 && (
              <tr>
                <td colSpan={10} className="empty">
                  No studies found. Send images from a modality (DICOM C-STORE) or use Upload.
                </td>
              </tr>
            )}
          </tbody>
        </table>
        {loading && <div className="muted pad">Searching…</div>}
      </div>
    </div>
  );
}
