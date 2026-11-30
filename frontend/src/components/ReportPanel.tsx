import { useEffect, useState } from "react";
import { api, post, put, type Analysis, type Report } from "../api";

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

  useEffect(() => {
    api<Report | null>(`/api/reports/${studyId}`).then((r) => {
      setReport(r);
      setFindings(r?.findings ?? "");
      setImpression(r?.impression ?? "");
    });
  }, [studyId]);

  useEffect(() => {
    if (!draftFrom?.result) return;
    const t = analysisToText(draftFrom);
    setFindings((f) => (f.trim() ? f + "\n\n--- AI draft (verify) ---\n" + t.findings : t.findings));
    setImpression((i) => (i.trim() ? i + "\n" + t.impression : t.impression));
    setAiId(draftFrom.id);
    setMsg("AI draft inserted. Review and edit every statement before signing.");
  }, [draftFrom]);

  const final = report?.status === "final";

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
    if (!confirm("Sign and finalize this report? It cannot be edited afterwards.")) return;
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

  return (
    <div className="report-panel">
      {report && (
        <div className="tiny muted">
          {final ? `Signed by ${report.signed_by} on ${new Date(report.signed_at!).toLocaleString()}` : `Draft by ${report.author}`}
          {report.ai_assisted && " · AI-assisted"}
        </div>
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
    </div>
  );
}
