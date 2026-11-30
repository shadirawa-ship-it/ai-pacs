import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { ageFrom, api, canUseAI, del, fmtDate, post, type AIImage, type Analysis, type Series, type StudyDetail } from "../api";
import { useAuth } from "../App";
import { ModalityBadges, ReportBadge } from "../components/Badges";
import ImageViewer from "../components/ImageViewer";
import AIPanel from "../components/AIPanel";
import ReportPanel from "../components/ReportPanel";

interface Modality {
  name: string;
  aet: string;
}

export default function StudyPage() {
  const { id = "" } = useParams();
  const { user } = useAuth();
  const nav = useNavigate();
  const [study, setStudy] = useState<StudyDetail | null>(null);
  const [error, setError] = useState("");
  const [series, setSeries] = useState<Series | null>(null);
  const [jump, setJump] = useState<{ instance: string; frame: number } | null>(null);
  const [tab, setTab] = useState<"ai" | "report">(canUseAI(user) ? "ai" : "report");
  const [draft, setDraft] = useState<Analysis | null>(null);
  const [nodes, setNodes] = useState<Modality[]>([]);
  const [sendTo, setSendTo] = useState("");
  const [note, setNote] = useState("");

  const load = useCallback(() => {
    api<StudyDetail>(`/api/studies/${id}`)
      .then((s) => {
        setStudy(s);
        setSeries((cur) => cur ?? s.series.find((x) => x.instance_count > 0) ?? null);
      })
      .catch((e) => setError(e.message));
  }, [id]);

  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    if (user?.role !== "viewer") api<Modality[]>("/api/admin/modalities").then(setNodes).catch(() => {});
  }, [user]);

  const showImage = (img: AIImage) => {
    const s = study?.series.find((x) => x.id === img.series_id) ?? null;
    setSeries(s);
    setJump({ instance: img.instance_id, frame: img.frame });
  };

  async function send() {
    if (!sendTo) return;
    setNote(`Sending to ${sendTo}…`);
    try {
      await post(`/api/studies/${id}/send`, { modality: sendTo });
      setNote(`Sent to ${sendTo}.`);
    } catch (e) {
      setNote((e as Error).message);
    }
  }

  async function remove() {
    if (!confirm("Permanently delete this study from the archive? This cannot be undone.")) return;
    await del(`/api/studies/${id}`);
    nav("/");
  }

  if (error) return <div className="page"><div className="error">{error}</div><Link to="/">Back</Link></div>;
  if (!study) return <div className="page muted">Loading…</div>;

  return (
    <div className="study">
      <div className="study-head card">
        <div>
          <div className="pt-name">{study.patient_name || "Unknown"}</div>
          <div className="muted small">
            ID {study.patient_id} · {ageFrom(study.patient_birth_date, study.study_date)} {study.patient_sex} · DOB {fmtDate(study.patient_birth_date)}
          </div>
        </div>
        <div>
          <div className="strong">{study.description || "Study"}</div>
          <div className="muted small">
            {fmtDate(study.study_date)} · Acc {study.accession || "—"} · {study.series.length} series · {study.instance_count} images
          </div>
        </div>
        <ModalityBadges mods={study.modalities} />
        <ReportBadge status={study.report_status} />
        <span className="spacer" />
        <a className="button" href={`/ohif/viewer?StudyInstanceUIDs=${encodeURIComponent(study.study_uid)}`} target="_blank" rel="noreferrer">
          Open full viewer
        </a>
        {(user?.role === "admin" || user?.role === "radiologist") && (
          <a className="button ghost" href={`/api/studies/${id}/archive`}>Download</a>
        )}
        {nodes.length > 0 && user?.role !== "viewer" && (
          <span className="send">
            <select value={sendTo} onChange={(e) => setSendTo(e.target.value)}>
              <option value="">Send to…</option>
              {nodes.map((n) => <option key={n.name} value={n.name}>{n.name} ({n.aet})</option>)}
            </select>
            <button className="ghost sm" onClick={send} disabled={!sendTo}>Send</button>
          </span>
        )}
        {user?.role === "admin" && <button className="danger sm" onClick={remove}>Delete</button>}
      </div>
      {note && <div className="notice small">{note}</div>}

      <div className="study-body">
        <aside className="series-list card">
          {study.series.map((s) => (
            <button key={s.id} className={`series-item ${series?.id === s.id ? "active" : ""}`} onClick={() => { setSeries(s); setJump(null); }}>
              {s.first_instance ? (
                <img src={`/api/instances/${s.first_instance}/preview`} alt="" loading="lazy" />
              ) : (
                <div className="noimg" />
              )}
              <div>
                <div className="strong small">{s.modality} · S{s.number}</div>
                <div className="tiny">{s.description || "(no description)"}</div>
                <div className="tiny muted">{s.instance_count} img</div>
              </div>
            </button>
          ))}
        </aside>

        <section className="viewer-wrap">
          <ImageViewer series={series} jumpTo={jump} />
        </section>

        <aside className="side card">
          <div className="tabs">
            {canUseAI(user) && <button className={tab === "ai" ? "on" : ""} onClick={() => setTab("ai")}>AI Assistant</button>}
            <button className={tab === "report" ? "on" : ""} onClick={() => setTab("report")}>Report</button>
          </div>
          <div style={{ display: tab === "ai" ? "block" : "none" }}>
            {canUseAI(user) && (
              <AIPanel studyId={id} onShowImage={showImage} onUseInReport={(a) => { setDraft(a); setTab("report"); }} />
            )}
          </div>
          <div style={{ display: tab === "report" ? "block" : "none" }}>
            <ReportPanel studyId={id} canEdit={canUseAI(user)} draftFrom={draft} onChanged={load} />
          </div>
        </aside>
      </div>
    </div>
  );
}
