import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, canUpload, fmtDate, post, put, type Order } from "../api";
import { useAuth } from "../App";

const MODALITIES = ["CT", "MR", "US", "CR", "DX", "XA", "RF", "MG", "NM", "PT"];
const STATUS_LABEL: Record<Order["status"], string> = {
  scheduled: "Scheduled",
  in_progress: "In progress",
  completed: "Images received",
  cancelled: "Cancelled",
};

function isoDay(d: Date) {
  const off = d.getTimezoneOffset() * 60000;
  return new Date(d.getTime() - off).toISOString().slice(0, 10);
}

function shiftDay(day: string, n: number) {
  const d = new Date(day + "T12:00");
  d.setDate(d.getDate() + n);
  return isoDay(d);
}

type Draft = Omit<Order, "id" | "status" | "study_id" | "study_instance_uid" | "source" | "created_at" | "issuer" |
  "requested_procedure_id" | "placer_order" | "procedure_code">;

const emptyDraft = (day: string): Draft => ({
  accession: "", patient_id: "", patient_name: "", patient_birth_date: "", patient_sex: "", modality: "CT",
  station_aet: "", scheduled_at: `${day}T${new Date().toTimeString().slice(0, 5)}`, procedure_description: "",
  referring_physician: "", reason: "", priority: "routine",
});

export default function Orders() {
  const { user } = useAuth();
  const canEdit = canUpload(user);
  const [day, setDay] = useState(() => isoDay(new Date()));
  const [status, setStatus] = useState("scheduled,in_progress,completed");
  const [q, setQ] = useState("");
  const [rows, setRows] = useState<Order[]>([]);
  const [error, setError] = useState("");
  const [editing, setEditing] = useState<{ id: number | null; draft: Draft } | null>(null);

  const load = useCallback(async () => {
    setError("");
    const p = new URLSearchParams({ day, status });
    if (q.trim()) p.set("q", q.trim());
    try {
      setRows(await api<Order[]>(`/api/orders?${p}`));
    } catch (e) {
      setError((e as Error).message);
    }
  }, [day, status, q]);

  useEffect(() => {
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [day, status]);

  async function setOrderStatus(o: Order, s: Order["status"]) {
    if (s === "cancelled" && !confirm(`Cancel ${o.procedure_description || o.modality} for ${o.patient_name}? It is removed from the scanner worklist.`)) return;
    try {
      await post(`/api/orders/${o.id}/status`, { status: s });
      load();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!editing) return;
    const body = { ...editing.draft, patient_birth_date: editing.draft.patient_birth_date.replaceAll("-", "") };
    try {
      if (editing.id) await put(`/api/orders/${editing.id}`, body);
      else await post("/api/orders", body);
      setEditing(null);
      setDay(editing.draft.scheduled_at.slice(0, 10));
      load();
    } catch (err) {
      setError((err as Error).message);
    }
  }

  const edit = (o: Order) =>
    setEditing({
      id: o.id,
      draft: {
        accession: o.accession, patient_id: o.patient_id, patient_name: o.patient_name,
        patient_birth_date: fmtDate(o.patient_birth_date), patient_sex: o.patient_sex, modality: o.modality,
        station_aet: o.station_aet, scheduled_at: o.scheduled_at, procedure_description: o.procedure_description,
        referring_physician: o.referring_physician, reason: o.reason, priority: o.priority,
      },
    });

  const d = editing?.draft;
  const setD = (k: keyof Draft) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
    editing && setEditing({ ...editing, draft: { ...editing.draft, [k]: e.target.value } });

  return (
    <div className="page">
      <form className="card filters" onSubmit={(e) => { e.preventDefault(); load(); }}>
        <div className="quick">
          <button type="button" className="ghost sm" onClick={() => setDay(shiftDay(day, -1))} aria-label="Previous day">‹</button>
          <input type="date" value={day} onChange={(e) => e.target.value && setDay(e.target.value)} aria-label="Day" />
          <button type="button" className="ghost sm" onClick={() => setDay(shiftDay(day, 1))} aria-label="Next day">›</button>
          <button type="button" className="ghost sm" onClick={() => setDay(isoDay(new Date()))}>Today</button>
        </div>
        <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
          <option value="scheduled,in_progress,completed">Active and done</option>
          <option value="scheduled,in_progress">Waiting for images</option>
          <option value="completed">Images received</option>
          <option value="cancelled">Cancelled</option>
          <option value="">All</option>
        </select>
        <input placeholder="Patient, ID, accession, procedure" value={q} onChange={(e) => setQ(e.target.value)} />
        <button type="submit">Search</button>
        {canEdit && <button type="button" className="secondary" onClick={() => setEditing({ id: null, draft: emptyDraft(day) })}>New order</button>}
      </form>

      {error && <div className="error">{error}</div>}

      {editing && d && (
        <form className="card pad order-form" onSubmit={save}>
          <h3>{editing.id ? `Edit order ${d.accession}` : "New order"}</h3>
          <div className="form-grid">
            <label>Patient name (Family^Given)<input required value={d.patient_name} onChange={setD("patient_name")} placeholder="DOE^JANE" /></label>
            <label>Patient ID / MRN<input required value={d.patient_id} onChange={setD("patient_id")} /></label>
            <label>Birth date<input type="date" value={d.patient_birth_date} onChange={setD("patient_birth_date")} /></label>
            <label>Sex
              <select value={d.patient_sex} onChange={setD("patient_sex")}>
                <option value="">—</option><option value="F">F</option><option value="M">M</option><option value="O">O</option>
              </select>
            </label>
            <label>Modality
              <select value={d.modality} onChange={setD("modality")}>{MODALITIES.map((m) => <option key={m}>{m}</option>)}</select>
            </label>
            <label>Procedure<input value={d.procedure_description} onChange={setD("procedure_description")} placeholder="CT chest with contrast" /></label>
            <label>Scheduled<input type="datetime-local" required value={d.scheduled_at} onChange={setD("scheduled_at")} /></label>
            <label>Priority
              <select value={d.priority} onChange={setD("priority")}>
                <option value="routine">Routine</option><option value="urgent">Urgent</option><option value="stat">STAT</option>
              </select>
            </label>
            <label>Scanner AE title (optional)<input value={d.station_aet} onChange={setD("station_aet")} maxLength={16} placeholder="Any scanner" /></label>
            <label>Referring physician<input value={d.referring_physician} onChange={setD("referring_physician")} /></label>
            {!editing.id && <label>Accession (blank = automatic)<input value={d.accession} onChange={setD("accession")} maxLength={16} /></label>}
          </div>
          <label>Reason for exam / clinical indication
            <textarea rows={2} value={d.reason} onChange={setD("reason")} placeholder="Shared with the AI assistant as the clinical question (identifiers removed)" />
          </label>
          <div className="row">
            <button type="submit">{editing.id ? "Save" : "Schedule"}</button>
            <button type="button" className="ghost" onClick={() => setEditing(null)}>Close</button>
          </div>
        </form>
      )}

      <div className="card table-wrap">
        <table className="worklist orders">
          <thead>
            <tr>
              <th>Time</th>
              <th>Patient</th>
              <th>ID</th>
              <th>Modality</th>
              <th>Procedure</th>
              <th>Accession</th>
              <th>Priority</th>
              <th>Status</th>
              <th>Source</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {rows.map((o) => (
              <tr key={o.id} className={`nohover ${o.status === "cancelled" ? "muted" : ""}`}>
                <td>{o.scheduled_at.slice(11, 16)}</td>
                <td className="strong">{o.patient_name.replaceAll("^", " ")}</td>
                <td>{o.patient_id}</td>
                <td><span className="badge">{o.modality}</span>{o.station_aet && <span className="tiny muted"> {o.station_aet}</span>}</td>
                <td title={o.reason}>{o.procedure_description}</td>
                <td>{o.accession}</td>
                <td>{o.priority !== "routine" ? <span className={`badge prio-${o.priority}`}>{o.priority.toUpperCase()}</span> : <span className="muted small">Routine</span>}</td>
                <td><span className={`badge st-${o.status}`}>{STATUS_LABEL[o.status]}</span></td>
                <td className="small muted">{o.source.toUpperCase()}</td>
                <td className="actions">
                  {o.study_id && <Link className="button ghost sm" to={`/studies/${o.study_id}`}>Open study</Link>}
                  {canEdit && o.status === "scheduled" && <button className="ghost sm" onClick={() => edit(o)}>Edit</button>}
                  {canEdit && o.status === "scheduled" && <button className="ghost sm" onClick={() => setOrderStatus(o, "in_progress")}>Start</button>}
                  {canEdit && o.status === "in_progress" && <button className="ghost sm" onClick={() => setOrderStatus(o, "scheduled")}>Back to worklist</button>}
                  {canEdit && (o.status === "scheduled" || o.status === "in_progress") && <button className="danger sm" onClick={() => setOrderStatus(o, "cancelled")}>Cancel</button>}
                  {canEdit && o.status === "cancelled" && <button className="ghost sm" onClick={() => setOrderStatus(o, "scheduled")}>Restore</button>}
                </td>
              </tr>
            ))}
            {rows.length === 0 && (
              <tr><td colSpan={10} className="empty">No orders for this day. Orders arrive from the RIS/HIS (HL7 or FHIR) or can be entered here.</td></tr>
            )}
          </tbody>
        </table>
      </div>
      <p className="muted small">
        Scheduled orders appear on each scanner's DICOM modality worklist (query the PACS AE title on the DICOM port).
        "Start" takes an exam off the worklist while it is being performed. When the images arrive, the order is marked
        received automatically and linked to the study.
      </p>
    </div>
  );
}
