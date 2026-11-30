import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { api, del, post, streamChat, type AIImage, type Analysis, type ChatMsg } from "../api";

interface Props {
  studyId: string;
  onShowImage: (img: AIImage) => void;
  onUseInReport: (a: Analysis) => void;
}

interface AIStatus {
  enabled: boolean;
  mock: boolean;
  model: string;
  disclaimer: string;
}

export default function AIPanel({ studyId, onShowImage, onUseInReport }: Props) {
  const [status, setStatus] = useState<AIStatus | null>(null);
  const [analyses, setAnalyses] = useState<Analysis[]>([]);
  const [question, setQuestion] = useState("");
  const [includePrior, setIncludePrior] = useState(true);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState("");
  const [chat, setChat] = useState<ChatMsg[]>([]);
  const [msg, setMsg] = useState("");
  const [streaming, setStreaming] = useState(false);
  const chatEnd = useRef<HTMLDivElement>(null);

  useEffect(() => {
    api<AIStatus>("/api/ai/status").then(setStatus).catch(() => {});
    api<Analysis[]>(`/api/ai/studies/${studyId}/analyses`).then(setAnalyses).catch(() => {});
    api<ChatMsg[]>(`/api/ai/studies/${studyId}/chat`).then(setChat).catch(() => {});
  }, [studyId]);

  useEffect(() => {
    chatEnd.current?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  }, [chat]);

  const latest = analyses.find((a) => a.status === "complete") ?? null;

  async function run() {
    setRunning(true);
    setError("");
    try {
      const a = await post<Analysis>(`/api/ai/studies/${studyId}/analyze`, { clinical_question: question || null, include_prior: includePrior });
      setAnalyses([a, ...analyses]);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRunning(false);
    }
  }

  async function acknowledge() {
    if (!latest) return;
    const a = await post<Analysis>(`/api/ai/analyses/${latest.id}/acknowledge`);
    setAnalyses(analyses.map((x) => (x.id === a.id ? a : x)));
    window.dispatchEvent(new Event("pacs:alerts-changed"));
  }

  async function send(e: React.FormEvent) {
    e.preventDefault();
    const text = msg.trim();
    if (!text || streaming) return;
    setMsg("");
    setStreaming(true);
    setChat((c) => [...c, { role: "user", content: text }, { role: "assistant", content: "" }]);
    try {
      await streamChat(`/api/ai/studies/${studyId}/chat`, text, (delta) =>
        setChat((c) => {
          const copy = c.slice();
          const last = copy[copy.length - 1];
          copy[copy.length - 1] = { ...last, content: last.content + delta };
          return copy;
        }),
      );
    } catch (err) {
      setChat((c) => {
        const copy = c.slice();
        copy[copy.length - 1] = { role: "assistant", content: `⚠ ${(err as Error).message}` };
        return copy;
      });
    } finally {
      setStreaming(false);
    }
  }

  if (status && !status.enabled) {
    return (
      <div className="ai-panel">
        <div className="notice">
          The AI assistant is not configured. An administrator can set <code>ANTHROPIC_API_KEY</code> (or{" "}
          <code>AI_MOCK=true</code> for a demo) and restart the API.
        </div>
      </div>
    );
  }

  const r = latest?.result;
  const imgByIndex = (i: number) => latest?.images?.find((x) => x.index === i);

  return (
    <div className="ai-panel">
      <div className="disclaimer">
        <strong>Decision support only.</strong> {status?.disclaimer}
        {status?.mock && <div className="tiny">Demo mode: no AI model is called.</div>}
      </div>

      <div className="ai-run">
        <textarea
          placeholder="Clinical indication / question (optional). Do not include names or IDs."
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          rows={2}
          maxLength={2000}
        />
        <label className="inline small">
          <input type="checkbox" checked={includePrior} onChange={(e) => setIncludePrior(e.target.checked)} />
          Compare with the patient's most relevant prior study (if any)
        </label>
        <button onClick={run} disabled={running}>
          {running ? "Analyzing… (can take 1–3 min)" : latest ? "Re-run AI analysis" : "Run AI analysis"}
        </button>
        {error && <div className="error">{error}</div>}
      </div>

      {r && latest && (
        <div className="ai-result">
          {r.critical_alert && (
            <div className="critical-box">
              <strong>Possible critical finding, needs immediate human review:</strong> {r.critical_alert_reason}
              <div className="row">
                {latest.alert_acknowledged ? (
                  <span className="tiny">Acknowledged</span>
                ) : (
                  <button className="ghost sm" onClick={acknowledge}>Acknowledge alert</button>
                )}
              </div>
            </div>
          )}
          <div className="meta tiny muted">
            {latest.model} · {new Date(latest.created_at).toLocaleString()}
            {latest.trigger === "auto" && " · automatic triage on arrival"} · {latest.images?.filter((i) => !i.prior).length ?? 0} images sampled
            {latest.prior_study_id && <> · compared with <Link to={`/studies/${latest.prior_study_id}`}>prior study</Link></>}
          </div>
          {latest.clinical_question && <p className="small muted">Indication used: {latest.clinical_question}</p>}
          <h4>Exam</h4>
          <p>{r.exam_summary}</p>
          <p className="muted small">Quality: {r.image_quality}</p>
          {r.comparison && (
            <>
              <h4>Comparison</h4>
              <p>{r.comparison}</p>
            </>
          )}

          <h4>Findings</h4>
          {r.findings.length === 0 && <p className="muted">No findings listed.</p>}
          {r.findings.map((f, i) => (
            <div key={i} className={`finding sev-${f.severity}`}>
              <div className="finding-head">
                <strong>{f.title}</strong>
                <span className={`badge sev ${f.severity}`}>{f.severity}</span>
                <span className="badge conf">conf: {f.confidence}</span>
              </div>
              <div className="small muted">{f.location}</div>
              <p>{f.description}</p>
              {f.image_refs.length > 0 && (
                <div className="refs">
                  {f.image_refs.map((n) => {
                    const img = imgByIndex(n);
                    if (!img) return null;
                    const title = `${img.prior ? "PRIOR · " : ""}${img.series_description} ${img.position}${img.window ? ` · ${img.window} window` : ""}`;
                    return img.prior && latest.prior_study_id ? (
                      <Link key={n} className="button ghost sm" to={`/studies/${latest.prior_study_id}`} title={title}>
                        Prior image {n}
                      </Link>
                    ) : (
                      <button key={n} className="ghost sm" onClick={() => onShowImage(img)} title={title}>
                        Image {n}
                      </button>
                    );
                  })}
                </div>
              )}
            </div>
          ))}

          <h4>Impression</h4>
          <ol>{r.impression.map((x, i) => <li key={i}>{x}</li>)}</ol>

          {r.differential_diagnosis.length > 0 && (
            <>
              <h4>Differential</h4>
              <ul>
                {r.differential_diagnosis.map((d, i) => (
                  <li key={i}>
                    <strong>{d.diagnosis}</strong> <span className="muted">({d.likelihood})</span>: {d.rationale}
                  </li>
                ))}
              </ul>
            </>
          )}
          {r.recommendations.length > 0 && (
            <>
              <h4>Recommendations</h4>
              <ul>{r.recommendations.map((x, i) => <li key={i}>{x}</li>)}</ul>
            </>
          )}
          <h4>Limitations</h4>
          <ul className="muted small">{r.limitations.map((x, i) => <li key={i}>{x}</li>)}</ul>

          <button className="secondary" onClick={() => onUseInReport(latest)}>Copy draft into report</button>
        </div>
      )}
      {analyses[0]?.status === "failed" && !running && (
        <div className="error small">Last run failed: {analyses[0].error}</div>
      )}

      <div className="chat">
        <div className="chat-head">
          <h4>Ask the AI about this study</h4>
          {chat.length > 0 && (
            <button className="ghost sm" onClick={() => del(`/api/ai/studies/${studyId}/chat`).then(() => setChat([]))}>
              Clear
            </button>
          )}
        </div>
        <div className="chat-log">
          {chat.map((m, i) => (
            <div key={i} className={`bubble ${m.role}`}>
              {m.content || (streaming && i === chat.length - 1 ? "…" : "")}
            </div>
          ))}
          <div ref={chatEnd} />
        </div>
        <form onSubmit={send} className="chat-input">
          <input
            value={msg}
            onChange={(e) => setMsg(e.target.value)}
            placeholder="e.g. Is there any sign of pneumothorax?"
            disabled={streaming}
            maxLength={4000}
          />
          <button disabled={streaming || !msg.trim()}>Send</button>
        </form>
      </div>
    </div>
  );
}
