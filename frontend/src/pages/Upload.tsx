import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api";

interface Result {
  stored: number;
  already_stored: number;
  failed: number;
  studies: string[];
  errors: string[];
}
interface SystemInfo {
  dicom_aet: string;
  dicom_port: number;
  dicom_host: string;
}

const BATCH = 50;

export default function Upload() {
  const [files, setFiles] = useState<File[]>([]);
  const [progress, setProgress] = useState(0);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Result | null>(null);
  const [drag, setDrag] = useState(false);
  const [error, setError] = useState("");
  const [sys, setSys] = useState<SystemInfo | null>(null);

  useEffect(() => {
    api<SystemInfo>("/api/admin/system").then(setSys).catch(() => {});
  }, []);

  function addFiles(list: FileList | null) {
    if (list) setFiles((f) => [...f, ...Array.from(list)]);
  }

  async function upload() {
    setBusy(true);
    setError("");
    const total: Result = { stored: 0, already_stored: 0, failed: 0, studies: [], errors: [] };
    try {
      for (let i = 0; i < files.length; i += BATCH) {
        const fd = new FormData();
        files.slice(i, i + BATCH).forEach((f) => fd.append("files", f, f.name));
        const r = await api<Result>("/api/upload", { method: "POST", body: fd });
        total.stored += r.stored;
        total.already_stored += r.already_stored;
        total.failed += r.failed;
        total.studies = [...new Set([...total.studies, ...r.studies])];
        total.errors = [...total.errors, ...r.errors].slice(0, 50);
        setProgress(Math.min(100, Math.round(((i + BATCH) / files.length) * 100)));
      }
      setResult(total);
      setFiles([]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const size = files.reduce((s, f) => s + f.size, 0);

  return (
    <div className="page narrow">
      <h2>Import images</h2>
      <div
        className={`dropzone ${drag ? "drag" : ""}`}
        onDragOver={(e) => { e.preventDefault(); setDrag(true); }}
        onDragLeave={() => setDrag(false)}
        onDrop={(e) => { e.preventDefault(); setDrag(false); addFiles(e.dataTransfer.files); }}
      >
        <p>Drop DICOM files or ZIP archives here</p>
        <label className="button ghost">
          Choose files
          <input type="file" multiple hidden onChange={(e) => addFiles(e.target.files)} />
        </label>
        <label className="button ghost">
          Choose folder
          {/* @ts-expect-error non-standard attribute supported by all major browsers */}
          <input type="file" webkitdirectory="" hidden onChange={(e) => addFiles(e.target.files)} />
        </label>
      </div>
      {files.length > 0 && (
        <div className="card pad">
          {files.length} files · {(size / 1024 / 1024).toFixed(1)} MB
          <div className="row">
            <button onClick={upload} disabled={busy}>{busy ? `Uploading… ${progress}%` : "Upload to archive"}</button>
            <button className="ghost" onClick={() => setFiles([])} disabled={busy}>Clear</button>
          </div>
        </div>
      )}
      {error && <div className="error">{error}</div>}
      {result && (
        <div className="card pad">
          <strong>Import finished:</strong> {result.stored} stored, {result.already_stored} already in archive, {result.failed} failed.
          {result.studies.length > 0 && (
            <ul>
              {result.studies.map((s) => <li key={s}><Link to={`/studies/${s}`}>Open study {s.slice(0, 8)}…</Link></li>)}
            </ul>
          )}
          {result.errors.length > 0 && <ul className="small error">{result.errors.map((e, i) => <li key={i}>{e}</li>)}</ul>}
        </div>
      )}

      <h3>Send directly from modalities</h3>
      <div className="card pad">
        <p>Configure each scanner (CT, MRI, ultrasound, cath lab, X-ray, nuclear medicine…) with this DICOM destination:</p>
        <table className="kv">
          <tbody>
            <tr><td>AE Title</td><td><code>{sys?.dicom_aet ?? "AIPACS"}</code></td></tr>
            <tr><td>Host / IP</td><td><code>{sys?.dicom_host ?? "this server"}</code></td></tr>
            <tr><td>Port</td><td><code>{sys?.dicom_port ?? 4242}</code></td></tr>
          </tbody>
        </table>
        <p className="muted small">
          Images arrive via DICOM C-STORE and appear in the worklist automatically. The same AE title, host and port
          answer <strong>modality worklist (MWL) queries</strong>, so scanners can pick scheduled patients from the{" "}
          <Link to="/orders">Schedule</Link> instead of typing their details.
        </p>
      </div>
    </div>
  );
}
