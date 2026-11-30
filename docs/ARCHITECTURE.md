# AI PACS: architecture and plan

## Goal

A web-based Picture Archiving and Communication System for radiology that
receives images from every modality in a department (CT, MRI, ultrasound,
cath lab / angiography, X-ray, mammography, nuclear medicine, PET), stores and
indexes them, lets clinicians find and view studies in a browser, and offers an
AI assistant that drafts structured reads for the radiologist to review.

The AI is **decision support**. It never signs, never finalizes, and every
output is labeled as a draft that a qualified clinician must verify.

## Components

```
 Modalities (CT, MR, US, XA, CR/DX, NM, ...)
        │  DICOM C-STORE  (AE AIPACS, port 4242)
        ▼
 ┌──────────────┐   index    ┌──────────────┐
 │   Orthanc    │──────────▶ │  PostgreSQL  │◀─────────┐
 │ DICOM server │            │  orthanc db  │          │ app db (users,
 │ + DICOMweb   │            │  pacs db     │          │ reports, AI runs,
 │ + OHIF       │            └──────────────┘          │ audit log)
 └──────▲───────┘                                      │
        │ REST (internal, basic auth)           ┌──────┴──────┐
        ├───────────────────────────────────────│  API        │── Claude API
        │                                       │  FastAPI    │   (de-identified
        │ /ohif, /dicom-web (auth_request)      └──────▲──────┘    images + tags)
 ┌──────┴────────────────────────────────────────────┐ │ /api
 │ nginx (web container): React SPA + reverse proxy  │─┘
 └──────────────────────▲────────────────────────────┘
                        │ HTTPS (terminate TLS here or upstream)
                     Browser
```

| Service | Role |
|---|---|
| **orthanc** | DICOM listener (C-STORE/C-FIND/C-MOVE/C-ECHO), storage, DICOMweb (QIDO-RS, WADO-RS, STOW-RS), rendering of previews, OHIF viewer plugin. Its REST API is not published outside the Docker network. |
| **db** | PostgreSQL 16. Database `orthanc` holds the DICOM index; database `pacs` holds the application data. DICOM files themselves live on the `orthanc-storage` volume. |
| **api** | FastAPI. Authentication and roles, worklist search, upload (DICOM and ZIP), study send to remote nodes, reports with sign-off, audit log, and the AI agent. |
| **web** | nginx serving the React app. Proxies `/api` to the API and gates `/ohif` and `/dicom-web` with `auth_request`, so the viewer only works for signed-in users. |

## Image ingest

1. **DICOM network (primary).** Each scanner is configured with AE title
   `AIPACS`, the server's IP and port `4242`. Orthanc accepts C-STORE from any
   AE by default (`DICOM_ALWAYS_ALLOW_STORE`); lock this down per site.
2. **Browser upload.** Technologists can drag in files, folders or ZIP archives
   (CD/DVD imports).
3. **DICOMweb STOW-RS** at `/dicom-web/studies` for systems that push over HTTP.

All modality types are stored as received, including multi-frame objects
(ultrasound cine loops, XA runs, NM). Remote nodes (workstations, other PACS)
can be registered in Admin → DICOM nodes and studies sent to them.

## Orders and modality worklist

```
RIS/HIS ──HL7 ORM/OMI (MLLP :2575 or POST /api/hl7)──┐
EHR ─────FHIR ServiceRequest (POST /api/fhir)────────┤
Schedule page ───────────────────────────────────────┴─▶ API: orders table
                                                           │ writes one .wl file per scheduled order
                                                           ▼
scanner ──MWL C-FIND (:4242)──▶ Orthanc Worklists plugin ◀─ shared "worklists" volume
scanner ──C-STORE (:4242)─────▶ Orthanc ── StableStudy ──▶ API watcher: match by Study UID or
                                                           accession → order "completed", linked
```

* Each order gets an accession number (or keeps the RIS one) and a Study
  Instance UID up front, both sent to the scanner in the worklist, so images
  match their order exactly.
* Cancelled, started or completed orders leave the worklist at once. On start
  the API rewrites the folder from the database.
* The change-feed watcher runs whenever the worklist is enabled; AI triage is a
  separate switch on top of it.
* Field mapping for HL7 and FHIR: [INTEGRATIONS.md](INTEGRATIONS.md).

## Viewing

* **Quick viewer** in the study page: series thumbnails, scroll by wheel or
  keyboard, cine frames, invert, zoom. It uses server-rendered 8-bit previews
  and is meant for triage.
* **OHIF viewer** ("Open full viewer"): diagnostic-grade tools (windowing,
  measurements, MPR, hanging protocols) over DICOMweb, served by Orthanc's OHIF
  plugin behind the same login.

## AI agent

Flow for **Run AI analysis**:

1. **Select images.** Up to `AI_MAX_IMAGES` (default 24) frames, spread evenly
   across the study's image series (skipping SR, PR, KO, SEG, RT objects). For
   cine/multi-frame objects frames are sampled within the object.
2. **De-identify.** Images are rendered by Orthanc with the scanner's default
   windowing, downscaled to 1024 px, and for modalities that often burn
   demographics into pixels (US, XA, RF, ES, SC, OT) the top band is blacked
   out. Metadata is an allow-list of technical tags plus age (90+ bucketed)
   and sex. Names, IDs, dates, institution and accession never leave. The
   clinician's free-text question is scrubbed for names, dates, numbers,
   emails and ID patterns.
3. **Call Claude** (`claude-opus-5-5`, effort `high`) with a radiology
   decision-support system prompt and a strict JSON schema: exam summary,
   image quality, findings (location, severity, confidence, image references),
   impression, differential, recommendations, critical alert, limitations.
   Server-side refusal fallback is enabled.
4. **Store and show.** The result is saved with model, token usage and request
   id. The UI shows a decision-support banner, highlights critical alerts in
   the worklist, and links each finding to the referenced image.
5. **Follow-up chat.** The clinician can ask questions about the study; the
   same image context (prompt-cached) plus the draft is sent, answers stream
   back.
6. **Report.** "Copy draft into report" inserts the AI text, marked as a
   draft, into the report editor. Only a radiologist/admin can sign, and the
   report records that it was AI-assisted.

`AI_MOCK=true` runs the full pipeline without calling a model, for demos.

### CT windows

Each sampled CT slice is rendered twice with window presets chosen from the
body part / description: chest → lung (-600/1500) + mediastinal (40/400);
head → brain (40/80) + bone (600/2800); otherwise soft tissue (50/400) + bone
(400/1800). The model is told these are the same slice.

### Prior comparison

When enabled (default), the agent looks up the same PatientID's earlier studies,
prefers one sharing a modality, and adds up to `AI_PRIOR_MAX_IMAGES` (8) of its
images, the interval in months (never dates) and, if signed, its report
(name-scrubbed). The schema has a `comparison` field for interval change.

### Clinical indication

If the user gives no indication, the reason for exam on the study's order is
used, then the order tags in the images (Reason for Study, Requested Procedure
Description, ...). Either way it is scrubbed of names and identifiers first.

### Automatic triage

With `AUTO_TRIAGE=true` a background worker in the API follows Orthanc's
change feed. When a study becomes *stable* (no new image for 30 s) and
contains a modality in `AUTO_TRIAGE_MODALITIES`, it is analyzed once,
automatically (marked "auto"). The feed position is stored in the database so
restarts neither skip nor repeat studies; on first start it begins from "now"
instead of back-filling the archive. Run one API replica with auto-triage on.

Critical alerts:
* a red banner for radiologists/admins listing unacknowledged alerts, refreshed every 30 s;
* the worklist's "Critical first" sort puts them on top;
* "Acknowledge" records who and when (audited);
* optional `ALERT_WEBHOOK_URL` receives a JSON POST (study id, modality,
  reason, link) with no patient identifiers, e.g. for Teams/Slack/pager bridges.

### Known AI limitations (by design, documented to users)

* Sampled 8-bit renders, not full-fidelity volumes; no windowing control, no
  measurements, no priors comparison.
* General-purpose multimodal model, not an FDA/CE-cleared device. Outputs can
  be wrong. It is positioned for education, triage assistance and drafting.

## Security and privacy

Summary below; full details in [SECURITY.md](SECURITY.md) and the compliance
checklist in [COMPLIANCE.md](COMPLIANCE.md).

* Server-side sessions (random token in a `__Host-` httpOnly, Secure,
  SameSite=Strict cookie) with a 15-minute idle logoff and revocation; TOTP
  two-step verification (required in production); lockout and rate limits;
  NIST-style password policy. Roles: `admin`, `radiologist`, `technologist`, `viewer`.
* Every sign-in, search, study view, upload, download, delete, send, AI request,
  report view/save/sign, user and node change is written to a hash-chained,
  append-only audit log (Admin → Audit log), optionally forwarded as IHE ATNA
  DICOM audit messages over syslog/TLS.
* Orthanc's REST API and PostgreSQL are on an internal network with no internet
  access; nginx injects Orthanc credentials only after the user's session (and,
  for DICOMweb writes, role) is verified.
* Production overlay (`docker-compose.tls.yml`): HTTPS with HSTS and a strict
  CSP, DICOM TLS with client certificates, and a fail-closed config check.
* Only registered DICOM nodes (AE title + IP) may send images.

## Roadmap

**Phase 1 (this MVP):** ingest, archive, search, quick + OHIF viewers, upload,
AI draft read + chat, reports with sign-off, users/roles, audit, DICOM nodes.

**Phase 2 (in progress):**
* Done: prior-study comparison, CT window presets, automatic triage on
  arrival with critical-alert banner, acknowledgement, webhook and priority sort.
* Done: report templates per modality (scored by modality and study keywords,
  admin-editable), addenda to signed reports, PDF export (reportlab).
* Done: modality worklist (MWL) via the Orthanc Worklists plugin; orders from
  HL7 v2 (MLLP/HTTP), FHIR ServiceRequest or the Schedule page; automatic
  order-to-study linking. Next here: MPPS (procedure step status from the
  scanner) and ORU result messages back to the RIS.
* MIP for angiography / CTA in the AI context.
* DICOM SR output of signed reports.
* Done: MFA, automatic logoff, ATNA audit, HTTPS/DICOM TLS (see SECURITY.md).
* SSO (OIDC/SAML), per-site access rules, native MLLP over TLS.

**Phase 3:**
* Storage tiers / lifecycle (S3-compatible object storage plugin), HA Orthanc.
* Dedicated, regulated models for specific tasks (e.g. ICH, PE, nodule
  detection) alongside the general assistant.
* Teaching-file and IR procedure logging integration.
