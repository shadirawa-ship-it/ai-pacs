import { useEffect, useState } from "react";
import { api, del, patch, post, put, type ReportTemplate, type Role, type User } from "../api";

interface SystemInfo {
  dicom_aet: string;
  dicom_port: number;
  dicom_host: string;
  archive_online: boolean;
  archive_version?: string;
  count_patients?: number;
  count_studies?: number;
  count_series?: number;
  count_instances?: number;
  disk_size_mb?: number;
}
interface Node {
  name: string;
  aet: string;
  host: string;
  port: number;
  allow_query_retrieve: boolean;
}
interface Audit {
  id: number;
  ts: string;
  user: string | null;
  action: string;
  resource_type: string | null;
  resource_id: string | null;
  detail: unknown;
  ip: string | null;
  outcome: "success" | "failure";
}

const ROLES: Role[] = ["admin", "radiologist", "technologist", "viewer"];

export default function Admin() {
  const [tab, setTab] = useState<"system" | "users" | "nodes" | "templates" | "audit">("system");
  return (
    <div className="page">
      <div className="tabs big">
        {(["system", "users", "nodes", "templates", "audit"] as const).map((t) => (
          <button key={t} className={tab === t ? "on" : ""} onClick={() => setTab(t)}>
            {{ system: "System", users: "Users", nodes: "DICOM nodes", templates: "Report templates", audit: "Audit log" }[t]}
          </button>
        ))}
      </div>
      {tab === "system" && <SystemTab />}
      {tab === "users" && <UsersTab />}
      {tab === "nodes" && <NodesTab />}
      {tab === "templates" && <TemplatesTab />}
      {tab === "audit" && <AuditTab />}
    </div>
  );
}

function SystemTab() {
  const [s, setS] = useState<SystemInfo | null>(null);
  useEffect(() => { api<SystemInfo>("/api/admin/system").then(setS); }, []);
  if (!s) return <div className="muted">Loading…</div>;
  return (
    <div className="grid-cards">
      <div className="card pad stat"><div className="muted">Archive</div><div className={s.archive_online ? "ok" : "error"}>{s.archive_online ? `Online (Orthanc ${s.archive_version})` : "Offline"}</div></div>
      <div className="card pad stat"><div className="muted">DICOM listener</div><div><code>{s.dicom_aet}@{s.dicom_host}:{s.dicom_port}</code></div></div>
      <div className="card pad stat"><div className="muted">Patients</div><div className="big">{s.count_patients ?? "—"}</div></div>
      <div className="card pad stat"><div className="muted">Studies</div><div className="big">{s.count_studies ?? "—"}</div></div>
      <div className="card pad stat"><div className="muted">Images</div><div className="big">{s.count_instances ?? "—"}</div></div>
      <div className="card pad stat"><div className="muted">Storage</div><div className="big">{s.disk_size_mb ?? "—"} MB</div></div>
    </div>
  );
}

function UsersTab() {
  const [users, setUsers] = useState<User[]>([]);
  const [form, setForm] = useState({ email: "", name: "", password: "", role: "radiologist" as Role });
  const [err, setErr] = useState("");
  const load = () => api<User[]>("/api/users").then(setUsers);
  useEffect(() => { load(); }, []);

  async function create(e: React.FormEvent) {
    e.preventDefault();
    setErr("");
    try {
      await post("/api/users", form);
      setForm({ email: "", name: "", password: "", role: "radiologist" });
      load();
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  return (
    <>
      <form className="card pad row wrap" onSubmit={create}>
        <input placeholder="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
        <input placeholder="Email" type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} required />
        <input placeholder="Temporary password (min 12)" type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} required minLength={12} />
        <select value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
          {ROLES.map((r) => <option key={r}>{r}</option>)}
        </select>
        <button>Add user</button>
        {err && <div className="error">{err}</div>}
      </form>
      <div className="card table-wrap">
        <table>
          <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th><th>Security</th></tr></thead>
          <tbody>
            {users.map((u) => (
              <tr key={u.id}>
                <td>{u.name}</td>
                <td>{u.email}</td>
                <td>
                  <select value={u.role} onChange={(e) => patch(`/api/users/${u.id}`, { role: e.target.value }).then(load)}>
                    {ROLES.map((r) => <option key={r}>{r}</option>)}
                  </select>
                </td>
                <td>
                  <button className="ghost sm" onClick={() => patch(`/api/users/${u.id}`, { active: !u.active }).then(load).catch((e) => alert(e.message))}>
                    {u.active ? "Active · disable" : "Disabled · enable"}
                  </button>
                </td>
                <td className="row wrap">
                  <span className={`pill ${u.mfa_enabled ? "ok" : "bad"}`}>{u.mfa_enabled ? "2-step on" : "2-step off"}</span>
                  {u.must_change_password && <span className="pill">temp password</span>}
                  {u.locked && (
                    <button className="ghost sm" onClick={() => post(`/api/users/${u.id}/unlock`).then(load)}>Locked · unlock</button>
                  )}
                  {u.mfa_enabled && (
                    <button className="ghost sm" onClick={() => confirm(`Reset two-step verification for ${u.email}? They will enroll again at next sign-in.`) && post(`/api/users/${u.id}/mfa/reset`).then(load)}>
                      Reset 2-step
                    </button>
                  )}
                  <button className="ghost sm" onClick={() => {
                    const pw = prompt(`New temporary password for ${u.email} (min 12 characters). They must change it at next sign-in.`);
                    if (pw) patch(`/api/users/${u.id}`, { password: pw }).then(load).catch((e) => alert(e.message));
                  }}>Reset password</button>
                  <button className="ghost sm" onClick={() => confirm(`Sign ${u.email} out on every device?`) && post(`/api/users/${u.id}/sessions/revoke`).then(load)}>
                    Sign out everywhere
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

function NodesTab() {
  const [nodes, setNodes] = useState<Node[]>([]);
  const [form, setForm] = useState({ name: "", aet: "", host: "", port: 104, allow_query_retrieve: false });
  const [msg, setMsg] = useState("");
  const load = () => api<Node[]>("/api/admin/modalities").then(setNodes);
  useEffect(() => { load(); }, []);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    try {
      await put("/api/admin/modalities", form);
      setForm({ name: "", aet: "", host: "", port: 104, allow_query_retrieve: false });
      setMsg("");
      load();
    } catch (e) {
      setMsg((e as Error).message);
    }
  }
  async function echo(name: string) {
    setMsg(`C-ECHO ${name}…`);
    const r = await post<{ ok: boolean }>(`/api/admin/modalities/${name}/echo`);
    setMsg(`C-ECHO ${name}: ${r.ok ? "success" : "failed"}`);
  }

  return (
    <>
      <p className="muted">
        Only DICOM nodes listed here may send images to this PACS (matched on AE title and IP address). Register every
        modality (CT, MR, US, cath lab, X-ray, NM…) and every workstation or PACS you send studies to. Allow query/retrieve
        only for trusted workstations.
      </p>
      <form className="card pad row wrap" onSubmit={save}>
        <input placeholder="Name (e.g. CT1)" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required pattern="[A-Za-z0-9_-]{1,64}" />
        <input placeholder="AE Title" value={form.aet} onChange={(e) => setForm({ ...form, aet: e.target.value })} required maxLength={16} />
        <input placeholder="Host / IP" value={form.host} onChange={(e) => setForm({ ...form, host: e.target.value })} required />
        <input type="number" placeholder="Port" value={form.port} onChange={(e) => setForm({ ...form, port: +e.target.value })} required />
        <label className="row small">
          <input type="checkbox" checked={form.allow_query_retrieve} onChange={(e) => setForm({ ...form, allow_query_retrieve: e.target.checked })} />
          Allow query/retrieve
        </label>
        <button>Save node</button>
      </form>
      {msg && <div className="notice small">{msg}</div>}
      <div className="card table-wrap">
        <table>
          <thead><tr><th>Name</th><th>AE Title</th><th>Host</th><th>Port</th><th>Query/retrieve</th><th /></tr></thead>
          <tbody>
            {nodes.map((n) => (
              <tr key={n.name}>
                <td>{n.name}</td><td>{n.aet}</td><td>{n.host}</td><td>{n.port}</td><td>{n.allow_query_retrieve ? "allowed" : "—"}</td>
                <td className="row">
                  <button className="ghost sm" onClick={() => echo(n.name)}>Echo</button>
                  <button className="danger sm" onClick={() => del(`/api/admin/modalities/${n.name}`).then(load)}>Remove</button>
                </td>
              </tr>
            ))}
            {nodes.length === 0 && <tr><td colSpan={6} className="empty">No DICOM nodes registered yet. Modalities cannot send images until they are added here.</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}

function AuditTab() {
  const [rows, setRows] = useState<Audit[]>([]);
  const [action, setAction] = useState("");
  const [integrity, setIntegrity] = useState<{ ok: boolean; checked: number; first_bad_id: number | null } | null>(null);
  const verify = () => api<typeof integrity>("/api/admin/audit/verify").then(setIntegrity);
  const load = () => api<Audit[]>(`/api/admin/audit?limit=300${action ? `&action=${encodeURIComponent(action)}` : ""}`).then(setRows);
  useEffect(() => { load(); }, [action]); // eslint-disable-line react-hooks/exhaustive-deps
  return (
    <>
      <div className="row">
        <select value={action} onChange={(e) => setAction(e.target.value)}>
          <option value="">All actions</option>
          {["auth", "study", "ai", "report", "user", "modality", "audit", "privacy", "app"].map((a) => <option key={a} value={a}>{a}.*</option>)}
        </select>
        <button className="ghost" onClick={verify}>Verify integrity</button>
        <a className="button ghost" href={`/api/admin/audit?format=csv&limit=10000${action ? `&action=${encodeURIComponent(action)}` : ""}`}>Export CSV</a>
        {integrity && (
          <span className={integrity.ok ? "ok" : "error"}>
            {integrity.ok
              ? `Hash chain intact (${integrity.checked} events)`
              : `Tampering detected at event #${integrity.first_bad_id}`}
          </span>
        )}
      </div>
      <div className="card table-wrap">
        <table className="small">
          <thead><tr><th>Time</th><th>User</th><th>Action</th><th>Resource</th><th>Detail</th><th>IP</th><th>Outcome</th></tr></thead>
          <tbody>
            {rows.map((r) => (
              <tr key={r.id}>
                <td>{new Date(r.ts).toLocaleString()}</td>
                <td>{r.user ?? "—"}</td>
                <td><code>{r.action}</code></td>
                <td>{r.resource_type} {r.resource_id?.slice(0, 12)}</td>
                <td className="tiny">{r.detail ? JSON.stringify(r.detail).slice(0, 120) : ""}</td>
                <td>{r.ip}</td>
                <td className={r.outcome === "failure" ? "error" : ""}>{r.outcome}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}

const EMPTY_TEMPLATE = { name: "", modality: "", keywords: "", findings: "", impression: "", active: true };

function TemplatesTab() {
  const [items, setItems] = useState<ReportTemplate[]>([]);
  const [editing, setEditing] = useState<number | "new" | null>(null);
  const [form, setForm] = useState(EMPTY_TEMPLATE);
  const [err, setErr] = useState("");
  const load = () => api<ReportTemplate[]>("/api/report-templates?include_inactive=true").then(setItems);
  useEffect(() => { load(); }, []);

  function edit(t: ReportTemplate | null) {
    setErr("");
    setEditing(t ? t.id : "new");
    setForm(t ? { name: t.name, modality: t.modality ?? "", keywords: t.keywords, findings: t.findings, impression: t.impression, active: t.active } : EMPTY_TEMPLATE);
  }
  async function save(e: React.FormEvent) {
    e.preventDefault();
    try {
      const body = { ...form, modality: form.modality || null };
      if (editing === "new") await post("/api/report-templates", body);
      else await put(`/api/report-templates/${editing}`, body);
      setEditing(null);
      load();
    } catch (e) {
      setErr((e as Error).message);
    }
  }

  return (
    <div className="templates">
      <p className="muted">Structured templates radiologists can insert into a report. The best match for each study (modality and keywords in the study description or body part) is starred.</p>
      <div className="row"><button onClick={() => edit(null)}>New template</button></div>
      <div className="card table-wrap">
        <table>
          <thead><tr><th>Name</th><th>Modality</th><th>Keywords</th><th>Status</th><th /></tr></thead>
          <tbody>
            {items.map((t) => (
              <tr key={t.id}>
                <td>{t.name}</td><td>{t.modality ?? "any"}</td><td className="small">{t.keywords}</td>
                <td>{t.active ? "Active" : "Hidden"}</td>
                <td className="row">
                  <button className="ghost sm" onClick={() => edit(t)}>Edit</button>
                  <button className="danger sm" onClick={() => confirm(`Delete "${t.name}"?`) && del(`/api/report-templates/${t.id}`).then(load)}>Delete</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {editing !== null && (
        <form className="card pad template-form" onSubmit={save}>
          <div className="row wrap">
            <input placeholder="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} required />
            <input placeholder="Modality (blank = any)" value={form.modality} onChange={(e) => setForm({ ...form, modality: e.target.value })} maxLength={16} />
            <input placeholder="Keywords, comma separated" value={form.keywords} onChange={(e) => setForm({ ...form, keywords: e.target.value })} />
            <label className="inline"><input type="checkbox" checked={form.active} onChange={(e) => setForm({ ...form, active: e.target.checked })} /> Active</label>
          </div>
          <label>Findings<textarea rows={12} value={form.findings} onChange={(e) => setForm({ ...form, findings: e.target.value })} /></label>
          <label>Impression<textarea rows={4} value={form.impression} onChange={(e) => setForm({ ...form, impression: e.target.value })} /></label>
          {err && <div className="error">{err}</div>}
          <div className="row">
            <button>Save template</button>
            <button type="button" className="ghost" onClick={() => setEditing(null)}>Cancel</button>
          </div>
        </form>
      )}
    </div>
  );
}
