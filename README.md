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

### Load demo studies (synthetic, no real patients)

```bash
pip install pydicom pynetdicom numpy
python scripts/generate_demo_dicom.py demo-dicom    # CT (+ a prior), MR, US (+cine), CR, XA (cath), NM
python scripts/send_dicom.py demo-dicom --host localhost --port 4242 --aet AIPACS
```

The second command sends them over the DICOM network exactly like a scanner.
You can also drag the `demo-dicom` folder onto the **Upload** page.

### Connect a real modality

On the scanner, add a DICOM storage destination:

| Setting | Value |
|---|---|
| AE Title | `AIPACS` (or `DICOM_AET`) |
| Host | the server's IP (`DICOM_PUBLIC_HOST`) |
| Port | `4242` (or `DICOM_PORT`) |

To send studies back to a workstation, register it in **Admin → DICOM nodes**.

The same AE title, host and port also answer **modality worklist (MWL)**
queries: set them as the scanner's worklist provider and scheduled patients
appear on the console. Try it with a simulated RIS and scanner:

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
scripts/    synthetic DICOM generator, C-STORE sender
deploy/     database init
docs/       architecture, screenshots
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for the design, the AI
pipeline, privacy measures and the roadmap.

## Production checklist

- [ ] Serve over HTTPS (reverse proxy or load balancer), set `COOKIE_SECURE=true`
- [ ] Change every secret in `.env`; never commit `.env`
- [ ] Restrict which AE titles / IPs may send DICOM or query the worklist (Orthanc `DicomModalities`, firewall)
- [ ] HL7: keep the MLLP port on the hospital network only (`HL7_BIND`, `HL7_ALLOWED_IPS`, firewall); set a long random `INTEGRATION_API_KEY`
- [ ] Backups of the `db-data` and `orthanc-storage` volumes; disk encryption
- [ ] Data-processing agreement / BAA with the AI provider before sending any patient images
- [ ] Review local regulations on clinical decision-support software
