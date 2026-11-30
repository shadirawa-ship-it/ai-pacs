# AI PACS

A web-based Picture Archiving and Communication System for radiology with an
AI assistant for decision support.

* Receives images from **any DICOM modality**: CT, MRI, ultrasound, cath lab /
  angiography (XA), X-ray (CR/DX), mammography, nuclear medicine, PET.
* Archive, index and search studies (patient, ID, accession, date, modality).
* Browser viewing: a quick stack viewer plus the full **OHIF** diagnostic viewer.
* **AI assistant (Claude)** drafts a structured read (findings, impression,
  differential, critical alerts) from de-identified images and answers
  follow-up questions. Clearly labeled as decision support; a radiologist
  reviews, edits and signs the report.
* **Automatic triage:** new studies are analyzed as soon as they finish
  arriving; possible critical findings raise a banner, jump to the top of the
  worklist and can post to a webhook. The AI compares with the patient's prior
  study and sees CT in lung/soft-tissue/bone/brain windows.
* **Reporting:** structured templates per modality (best match starred and
  editable by admins), AI draft insertion, sign-off, addenda to signed reports
  and PDF export.
* **Orders and modality worklist:** orders arrive from the RIS/HIS over HL7 v2
  (MLLP or HTTP) or FHIR, or are entered on the Schedule page. Scanners pick
  patients from the DICOM worklist (MWL), and arriving images are linked to
  their order automatically. The order's reason for exam becomes the AI's
  clinical question.
* Roles, audit log, upload (files / folders / ZIP), send to remote DICOM nodes.

![Worklist](docs/screenshots/2-worklist.png)
![Study with AI assistant](docs/screenshots/3-study-ai.png)
![Schedule and modality worklist](docs/screenshots/13-schedule.png)

> **Not a medical device.** The AI output is a draft for decision support and
> may be wrong. Do not use with real patient data until you have completed the
> production checklist below.

## Quick start

Requirements: Docker with Compose.

```bash
cp .env.example .env
# edit .env: change every password/secret, set ADMIN_PASSWORD,
# and either ANTHROPIC_API_KEY=... or AI_MOCK=true
docker compose up -d --build
```

Open http://localhost:8080 and sign in with `ADMIN_EMAIL` / `ADMIN_PASSWORD`.
You are asked to choose a new password at first sign-in. For a real deployment
(HTTPS, DICOM TLS, MFA, production checks) follow [docs/SECURITY.md](docs/SECURITY.md).

### Load demo studies (synthetic, no real patients)

Only registered DICOM nodes may send images. First add the demo sender in
**Admin → DICOM nodes**: name `DEMO`, AE title `DEMO_MODALITY`, host = the IP the
PACS sees your machine as (for Docker Desktop / Linux usually the Docker bridge
gateway, e.g. `172.17.0.1`; the Orthanc log prints the rejected IP), port `104`.
Or, for a quick local demo only, set `DICOM_ALLOW_ANY_SENDER=true`.

```bash
pip install pydicom pynetdicom numpy
python scripts/generate_demo_dicom.py demo-dicom    # CT (+ a prior), MR, US (+cine), CR, XA (cath), NM
python scripts/send_dicom.py demo-dicom --host localhost --port 4242 --aet AIPACS
```

The last command sends them over the DICOM network exactly like a scanner.
You can also drag the `demo-dicom` folder onto the **Upload** page.

### Connect a real modality

On the scanner, add a DICOM storage destination:

| Setting | Value |
|---|---|
| AE Title | `AIPACS` (or `DICOM_AET`) |
| Host | the server's IP (`DICOM_PUBLIC_HOST`) |
| Port | `4242` (or `DICOM_PORT`) |

Then register the scanner in **Admin → DICOM nodes** (its AE title and IP
address); unregistered senders are refused. Workstations you send studies to are
registered the same way. With the TLS overlay, modalities connect with DICOM TLS
on port `2762` using a client certificate (see [docs/SECURITY.md](docs/SECURITY.md)).

The same AE title, host and port also answer **modality worklist (MWL)**
queries: set them as the scanner's worklist provider and scheduled patients
appear on the console (registered nodes only, like storage, unless
`DICOM_ALLOW_ANY_SENDER=true`). Try it with a simulated RIS and scanner:

```bash
python scripts/send_hl7.py --port 2575              # needs HL7_MLLP_ENABLED=true
python scripts/query_worklist.py --modality CT --acquire
```

The order turns "Images received" on the **Schedule** page about 30 seconds
after the last image. See [docs/INTEGRATIONS.md](docs/INTEGRATIONS.md) for the
HL7 and FHIR field mapping.

## Configuration (.env)

| Variable | Purpose |
|---|---|
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | First admin, created on first start |
| `POSTGRES_PASSWORD`, `ORTHANC_PASSWORD`, `JWT_SECRET` | Secrets, change them |
| `ENVIRONMENT` | `production` turns on fail-closed security checks |
| `FIELD_ENCRYPTION_KEY` | Encrypts MFA secrets in the database |
| `MFA_REQUIRED`, `SESSION_IDLE_MINUTES`, `SESSION_HOURS` | Two-step sign-in policy, automatic logoff, session lifetime |
| `PASSWORD_MIN_LENGTH`, `LOGIN_MAX_FAILURES`, `LOCKOUT_MINUTES` | Password policy and lockout |
| `DICOM_ALLOW_ANY_SENDER` | Accept DICOM from unregistered nodes (demo only, default `false`) |
| `AI_BAA_CONFIRMED` | Confirms a BAA/DPA with the AI provider; required for real AI calls in production |
| `AUDIT_SYSLOG_HOST`, `AUDIT_SYSLOG_PORT`, `AUDIT_SYSLOG_TLS` | Forward audit events (IHE ATNA, syslog over TLS) |
| `ORTHANC_BASIC_AUTH` | base64 of `ORTHANC_USER:ORTHANC_PASSWORD` (used by nginx for the viewer) |
| `DICOM_AET`, `DICOM_PORT`, `DICOM_PUBLIC_HOST` | DICOM listener shown to modalities |
| `ANTHROPIC_API_KEY` | Enables the AI assistant |
| `AI_MODEL` | Defaults to `claude-opus-5-5` |
| `AI_MOCK` | `true` runs the AI workflow without calling a model (demo) |
| `AI_MAX_IMAGES` | Images sampled per analysis (default 24) |
| `AI_PRIOR_MAX_IMAGES` | Images sampled from the prior study (default 8) |
| `AUTO_TRIAGE` | `true` analyzes every new study on arrival |
| `AUTO_TRIAGE_MODALITIES` | Modalities to auto-triage (default CT,MR,CR,DX,US,XA,NM,PT,MG,RF) |
| `ALERT_WEBHOOK_URL` | Optional POST target for critical AI alerts (no patient identifiers) |
| `PUBLIC_URL` | Base URL used in alert links |
| `REPORT_INSTITUTION` | Institution name printed on report PDFs |
| `HL7_MLLP_ENABLED` | `true` starts the HL7 v2 MLLP listener (port 2575) |
| `HL7_BIND`, `HL7_PORT` | Host interface/port the listener is published on (default `127.0.0.1:2575`) |
| `HL7_ALLOWED_IPS` | Comma-separated source IPs allowed to send HL7 (empty = any that can reach it) |
| `INTEGRATION_API_KEY` | `X-API-Key` for `POST /api/hl7` and `POST /api/fhir/ServiceRequest` |
| `ORDER_TIMEZONE` | Local time zone of scheduled times (e.g. `Asia/Riyadh`, default UTC) |
| `COOKIE_SECURE` | `true` when served over HTTPS |

## Roles

| Role | Can |
|---|---|
| admin | everything, users, DICOM nodes, audit log, delete studies |
| radiologist | view, AI assistant, write and sign reports, download, send, schedule orders |
| technologist | view, upload, send, schedule orders |
| viewer | view studies and signed reports |

## Development

```bash
# backend
cd backend && pip install -r requirements-dev.txt && pytest
# frontend (proxies /api to a running stack on :8080)
cd frontend && npm install && npm run dev
```

Project layout:

```
backend/    FastAPI app (auth, studies, AI agent, reports, admin)
frontend/   React + Vite SPA, nginx config
scripts/    synthetic DICOM generator, C-STORE sender, certificates, encrypted backup/restore
deploy/     database init, certificates (generated, not committed)
docs/       architecture, screenshots
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design, the AI
pipeline, privacy measures and the roadmap.

## Security and compliance

- [docs/SECURITY.md](docs/SECURITY.md): the security controls and the production
  deployment guide (HTTPS, DICOM TLS, MFA, secrets, backups, monitoring).
- [docs/COMPLIANCE.md](docs/COMPLIANCE.md): HIPAA Security Rule, GDPR, OWASP
  ASVS / Top 10, DICOM / IHE ATNA checklist, including what your organization
  still has to do (software alone cannot make a deployment "compliant").
- [SECURITY.md](SECURITY.md): how to report a vulnerability.

Short version for production: `ENVIRONMENT=production` with
`docker-compose.tls.yml`. The API then refuses to start with example secrets,
plain-HTTP cookies, MFA off or AI mock mode.

HL7: keep the MLLP port on the hospital network only (`HL7_BIND`,
`HL7_ALLOWED_IPS`, firewall) and set a long random `INTEGRATION_API_KEY`.
