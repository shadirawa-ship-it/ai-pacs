import { useEffect, useState } from "react";
import { api, post, put, type Analysis, type Report, type ReportTemplate } from "../api";

interface Props {
  studyId: string;
  canEdit: boolean;
  draftFrom: Analysis | null;
  onChanged: () => void;
}

export function analysisToText(a: Analysis): { findings: string; impression: string } {
  const r = a.result!;
  const findings = [
    `TECHNIQUE: ${r.exam_summary}`,
    ...(r.comparison ? ["", `COMPARISON: ${r.comparison}`] : []),
    "",
    "FINDINGS:",
    ...r.findings.map((f) => `- ${f.location ? f.location + ": " : ""}${f.description}`),
  ].join("\n");
  const impression = r.impression.map((x, i) => `${i + 1}. ${x}`).join("\n");
  return { findings, impression };
}

export default function ReportPanel({ studyId, canEdit, draftFrom, onChanged }: Props) {
  const [report, setReport] = useState<Report | null>(null);
  const [findings, setFindings] = useState("");
  const [impression, setImpression] = useState("");
  const [aiId, setAiId] = useState<number | null>(null);
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);
  const [templates, setTemplates] = useState<ReportTemplate[]>([]);
  const [addendum, setAddendum] = useState("");

  useEffect(() => {
    api<Report | null>(`/api/reports/${studyId}`).then((r) => {
      setReport(r);
      setFindings(r?.findings ?? "");
      setImpression(r?.impression ?? "");
    });
    if (canEdit) api<ReportTemplate[]>(`/api/report-templates?study_id=${studyId}`).then(setTemplates).catch(() => {});
  }, [studyId, canEdit]);

  useEffect(() => {
    if (!draftFrom?.result) return;
    const t = analysisToText(draftFrom);
    setFindings((f) => (f.trim() ? f + "\n\n--- AI draft (verify) ---\n" + t.findings : t.findings));
    setImpression((i) => (i.trim() ? i + "\n" + t.impression : t.impression));
    setAiId(draftFrom.id);
    setMsg("AI draft inserted. Review and edit every statement before signing.");
  }, [draftFrom]);

  const final = report?.status === "final";

  function applyTemplate(id: string) {
    const t = templates.find((x) => String(x.id) === id);
    if (!t) return;
    if ((findings.trim() || impression.trim()) && !confirm(`Replace the current text with the "${t.name}" template?`)) return;
    setFindings(t.findings);
    setImpression(t.impression);
    setMsg(`Template "${t.name}" inserted. Replace every [bracketed] placeholder.`);
  }

  async function save() {
    setBusy(true);
    try {
      const r = await put<Report>(`/api/reports/${studyId}`, { findings, impression, ai_analysis_id: aiId });
      setReport(r);
      setMsg("Draft saved.");
      onChanged();
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function sign() {
    if (/\[[^\]]*\]/.test(findings + impression) && !confirm("The report still contains [bracketed] placeholders. Sign anyway?")) return;
    if (!confirm("Sign and finalize this report? It cannot be edited afterwards (addenda are still possible).")) return;
    setBusy(true);
    try {
      await put<Report>(`/api/reports/${studyId}`, { findings, impression, ai_analysis_id: aiId });
      setReport(await post<Report>(`/api/reports/${studyId}/sign`));
      setMsg("Report signed.");
      onChanged();
    } catch (e) {
      setMsg((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function addAddendum(e: React.FormEvent) {
    e.preventDefault();
    if (!addendum.trim()) return;
    setBusy(true);
    try {
      setReport(await post<Report>(`/api/reports/${studyId}/addenda`, { text: addendum }));
      setAddendum("");
      setMsg("Addendum added.");
    } catch (err) {
      setMsg((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="report-panel">
      {report && (
        <div className="row spread">
          <span className="tiny muted">
            {final ? `Signed by ${report.signed_by} on ${new Date(report.signed_at!).toLocaleString()}` : `Draft by ${report.author}`}
            {report.ai_assisted && " · AI-assisted"}
          </span>
          <a className="button ghost sm" href={`/api/reports/${studyId}/pdf`} target="_blank" rel="noreferrer">
            {final ? "PDF" : "Draft PDF"}
          </a>
        </div>
      )}
      {canEdit && !final && templates.length > 0 && (
        <select value="" onChange={(e) => applyTemplate(e.target.value)} aria-label="Insert template">
          <option value="">Insert template…</option>
          {templates.map((t) => (
            <option key={t.id} value={t.id}>
              {t.suggested ? "★ " : ""}{t.name}{t.modality ? ` (${t.modality})` : ""}
            </option>
          ))}
        </select>
      )}
      <label>
        Findings
        <textarea rows={12} value={findings} onChange={(e) => setFindings(e.target.value)} readOnly={final || !canEdit} />
      </label>
      <label>
        Impression
        <textarea rows={5} value={impression} onChange={(e) => setImpression(e.target.value)} readOnly={final || !canEdit} />
      </label>
      {msg && <div className="notice small">{msg}</div>}
      {canEdit && !final && (
        <div className="row">
          <button className="secondary" onClick={save} disabled={busy}>Save draft</button>
          <button onClick={sign} disabled={busy || !(findings.trim() || impression.trim())}>Sign report</button>
        </div>
      )}

      {report && report.addenda.length > 0 && (
        <div className="addenda">
          <h4>Addenda</h4>
          {report.addenda.map((a, i) => (
            <div key={a.id} className="addendum">
              <div className="tiny muted">Addendum {i + 1} · {a.author} · {new Date(a.created_at).toLocaleString()}</div>
              <div className="pre">{a.text}</div>
            </div>
          ))}
        </div>
      )}
      {canEdit && final && (
        <form onSubmit={addAddendum} className="addendum-form">
          <label>
            Add addendum
            <textarea rows={3} value={addendum} onChange={(e) => setAddendum(e.target.value)} placeholder="Correction or additional information" />
          </label>
          <button className="secondary" disabled={busy || !addendum.trim()}>Add addendum</button>
        </form>
      )}
    </div>
  );
}
