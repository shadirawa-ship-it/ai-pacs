export type Role = "admin" | "radiologist" | "technologist" | "viewer";

export interface User {
  id: number;
  email: string;
  name: string;
  role: Role;
  active: boolean;
  mfa_enabled: boolean;
  must_change_password: boolean;
  mfa_enrollment_required: boolean;
  locked: boolean;
  last_login_at: string | null;
  session_idle_minutes: number;
}

/** First step of sign-in when the account has MFA turned on. */
export interface MfaChallenge {
  mfa_required: true;
  mfa_token: string;
}

/** Account still needs a password change or MFA enrollment before normal use. */
export const isRestricted = (u: User) => u.must_change_password || u.mfa_enrollment_required;

export interface StudySummary {
  id: string;
  study_uid: string;
  patient_name: string;
  patient_id: string;
  patient_birth_date: string;
  patient_sex: string;
  study_date: string;
  study_time: string;
  description: string;
  accession: string;
  referring_physician: string;
  institution: string;
  modalities: string[];
  series_count: number;
  instance_count: number;
  report_status: "draft" | "final" | null;
  ai_status: "pending" | "complete" | "failed" | null;
  ai_critical: boolean;
  ai_alert_acknowledged: boolean;
  ai_trigger: "manual" | "auto" | null;
}

export interface Series {
  id: string;
  series_uid: string;
  number: string;
  modality: string;
  description: string;
  body_part: string;
  instance_count: number;
  first_instance: string | null;
}

export interface StudyDetail extends StudySummary {
  series: Series[];
}

export interface Instance {
  id: string;
  number: string;
  frames: number;
}

export interface Finding {
  title: string;
  location: string;
  description: string;
  severity: "normal" | "incidental" | "significant" | "critical";
  confidence: "low" | "medium" | "high";
  image_refs: number[];
}

export interface AnalysisResult {
  exam_summary: string;
  image_quality: string;
  comparison?: string;
  findings: Finding[];
  impression: string[];
  differential_diagnosis: { diagnosis: string; likelihood: string; rationale: string }[];
  recommendations: string[];
  critical_alert: boolean;
  critical_alert_reason: string;
  limitations: string[];
}

export interface AIImage {
  index: number;
  series_id: string;
  instance_id: string;
  frame: number;
  modality: string;
  series_number: string;
  series_description: string;
  position: string;
  window?: string | null;
  prior?: boolean;
}

export interface Analysis {
  id: number;
  study_id: string;
  status: "pending" | "complete" | "failed";
  model: string;
  created_at: string;
  clinical_question: string | null;
  result: AnalysisResult | null;
  images: AIImage[] | null;
  error: string | null;
  disclaimer: string;
  trigger: "manual" | "auto";
  prior_study_id: string | null;
  critical: boolean;
  alert_acknowledged: boolean;
}

export interface CriticalAlert {
  analysis_id: number;
  study_id: string;
  created_at: string;
  trigger: "manual" | "auto";
  reason: string;
  patient_name: string;
  description: string;
}

export interface ChatMsg {
  id?: number;
  role: "user" | "assistant";
  content: string;
}

export interface Report {
  id: number;
  study_id: string;
  status: "draft" | "final";
  findings: string;
  impression: string;
  ai_assisted: boolean;
  ai_analysis_id: number | null;
  author: string | null;
  updated_at: string | null;
  signed_by: string | null;
  signed_at: string | null;
  addenda: { id: number; text: string; author: string | null; created_at: string }[];
}

export interface ReportTemplate {
  id: number;
  name: string;
  modality: string | null;
  keywords: string;
  findings: string;
  impression: string;
  active: boolean;
  suggested?: boolean;
}

export interface Order {
  id: number;
  accession: string;
  patient_id: string;
  issuer: string;
  patient_name: string;
  patient_birth_date: string;
  patient_sex: string;
  modality: string;
  station_aet: string;
  scheduled_at: string;
  procedure_code: string;
  procedure_description: string;
  requested_procedure_id: string;
  referring_physician: string;
  reason: string;
  priority: "routine" | "urgent" | "stat";
  status: "scheduled" | "in_progress" | "completed" | "cancelled";
  study_instance_uid: string;
  study_id: string | null;
  placer_order: string;
  source: "manual" | "hl7" | "fhir";
  created_at: string | null;
}

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

/** Header for background polling: it must not keep an idle session alive. */
export const BACKGROUND = { "X-PACS-Background": "1" };

export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (init.body && !(init.body instanceof FormData)) headers.set("Content-Type", "application/json");
  const res = await fetch(path, { ...init, headers, credentials: "same-origin" });
  if (!res.ok) {
    let msg = res.statusText;
    try {
      const body = await res.json();
      msg = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail ?? body);
    } catch {
      /* not json */
    }
    if (res.status === 401 && !path.startsWith("/api/auth/")) window.dispatchEvent(new Event("pacs:unauthorized"));
    if (res.status === 403 && (msg === "mfa_enrollment_required" || msg === "password_change_required"))
      window.dispatchEvent(new Event("pacs:account-setup"));
    throw new ApiError(res.status, msg);
  }
  if (res.status === 204) return undefined as T;
  return res.json() as Promise<T>;
}

export const post = <T,>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
export const put = <T,>(path: string, body: unknown) => api<T>(path, { method: "PUT", body: JSON.stringify(body) });
export const patch = <T,>(path: string, body: unknown) => api<T>(path, { method: "PATCH", body: JSON.stringify(body) });
export const del = <T,>(path: string) => api<T>(path, { method: "DELETE" });

/** Stream Server-Sent Events from a POST endpoint. */
export async function streamChat(
  path: string,
  message: string,
  onDelta: (text: string) => void,
): Promise<void> {
  const res = await fetch(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message }),
    credentials: "same-origin",
  });
  if (!res.ok || !res.body) {
    let msg = res.statusText;
    try {
      msg = (await res.json()).detail ?? msg;
    } catch {
      /* ignore */
    }
    throw new ApiError(res.status, msg);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const line = buf.slice(0, idx).trim();
      buf = buf.slice(idx + 2);
      if (!line.startsWith("data:")) continue;
      const evt = JSON.parse(line.slice(5));
      if (evt.type === "delta") onDelta(evt.text);
      else if (evt.type === "error") throw new ApiError(502, evt.message);
    }
  }
}

export function fmtDate(d: string): string {
  return d && d.length === 8 ? `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}` : d || "";
}

export function ageFrom(birth: string, studyDate: string): string {
  if (birth.length !== 8 || studyDate.length !== 8) return "";
  const b = new Date(+birth.slice(0, 4), +birth.slice(4, 6) - 1, +birth.slice(6, 8));
  const s = new Date(+studyDate.slice(0, 4), +studyDate.slice(4, 6) - 1, +studyDate.slice(6, 8));
  let a = s.getFullYear() - b.getFullYear();
  if (s.getMonth() < b.getMonth() || (s.getMonth() === b.getMonth() && s.getDate() < b.getDate())) a--;
  return `${a}y`;
}

export const canUseAI = (u: User | null) => !!u && (u.role === "admin" || u.role === "radiologist");
export const canUpload = (u: User | null) => !!u && u.role !== "viewer";
