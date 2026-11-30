# Security controls and production deployment

This page describes how AI PACS protects patient data and how to deploy it
securely. The matching compliance checklist (HIPAA, GDPR, OWASP, DICOM/IHE) is
in [COMPLIANCE.md](COMPLIANCE.md).

## Architecture at a glance

```
 Browsers ──HTTPS 443──▶ web (nginx, non-root)  ──▶ api (FastAPI, read-only FS, no caps)
                          │ TLS 1.2/1.3, HSTS, CSP     │        │
                          │ rate limits                │        └─egress─▶ Claude API (HTTPS, de-identified only)
                          └─▶ /ohif, /dicom-web ───────┤                   alert webhook (HTTPS), ATNA syslog (TLS)
                              (session-gated)          ▼
 Modalities ──DICOM TLS 2762 (mutual TLS)──▶ orthanc ──▶ db (PostgreSQL)
                                                  internal network: no internet, no published ports
```

| Network | Members | Purpose |
|---|---|---|
| `internal` (no internet) | db, orthanc, api, web | Database, archive REST API, backend API |
| `edge` | web, orthanc | Published ports: HTTPS and DICOM only |
| `egress` | api | Outbound HTTPS to the AI provider, webhook and audit syslog |

The PostgreSQL port and Orthanc's REST API are never published. The Orthanc
password is injected by nginx on proxied viewer requests and never reaches the
browser; the session cookie is stripped before requests reach Orthanc.

## Controls

### Authentication and sessions
- **Server-side sessions**: the cookie (`__Host-pacs_session` over HTTPS) holds
  a random 256-bit token; only its SHA-256 hash is stored. `HttpOnly`,
  `Secure`, `SameSite=Strict`. Sessions are revoked on logout, password change,
  role change, deactivation, or by an admin.
- **Automatic logoff**: sessions end after `SESSION_IDLE_MINUTES` (default 15)
  without user activity, and after `SESSION_HOURS` (default 10) in any case.
  Background polling (worklist refresh, alert banner) does not count as
  activity; the browser also clears the screen after the same idle time.
- **Two-step verification (TOTP, RFC 6238)** with any authenticator app, plus
  10 single-use recovery codes. Secrets are encrypted at rest (AES-256-GCM,
  `FIELD_ENCRYPTION_KEY`), recovery codes are hashed, and used codes cannot be
  replayed. `MFA_REQUIRED=true` (default in production) makes every user enroll
  before they can see any patient data. Admins can reset a lost device.
- **Password policy** (NIST SP 800-63B): at least 12 characters, common and
  context-specific passwords (email, name, "changeme"...) refused, no forced
  composition rules or expiry. bcrypt (cost 12). Admin-set and bootstrap
  passwords are temporary and must be changed at first sign-in.
- **Brute-force protection**: account lockout after `LOGIN_MAX_FAILURES` (5)
  failures for `LOCKOUT_MINUTES` (15); rate limits per IP and per account in the
  API and in nginx; one generic error message for unknown user, wrong password
  and locked account; constant-time password check for unknown users.

### Authorization (RBAC)
| Role | Can |
|---|---|
| viewer | Search and view studies and reports |
| technologist | + upload / send studies, DICOM echo |
| radiologist | + AI analysis and chat, write and sign reports, download |
| admin | + users, DICOM nodes, delete studies, audit log, privacy reports |

Checks run on every API endpoint. The viewer path (`/ohif`, `/dicom-web`) is
gated by nginx `auth_request`: reads need a signed-in user, DICOMweb writes
(STOW-RS) need an upload role, and DELETE/PUT are blocked outright.

### DICOM
- Only nodes registered in **Admin → DICOM nodes** may store, matched on AE title
  **and** IP address; the called AE title is checked. Registered nodes can
  query/retrieve only if "Allow query/retrieve" is ticked (least privilege).
- **DICOM TLS** (`docker-compose.tls.yml`): TLS 1.2+ on port 2762 with mutual
  authentication. Modalities present a client certificate signed by your CA;
  plaintext DICOM is not published.
- Orthanc runs with Lua execution and filesystem writes from REST disabled,
  error details hidden, and log de-identification on.

### Data protection
- **In transit**: HTTPS (TLS 1.2/1.3, Mozilla intermediate ciphers, HSTS),
  DICOM TLS, HTTPS to the AI provider, TLS for audit syslog.
- **At rest**: see "Encryption at rest" below (host-level). MFA secrets are
  additionally encrypted in the database.
- **Browser**: strict Content-Security-Policy (no inline or third-party scripts
  in the app; the OHIF viewer gets a separate same-origin-only policy),
  `X-Frame-Options`, `nosniff`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy`, COOP/CORP. API responses are `Cache-Control: no-store`.
- **Logs**: nginx access logs omit query strings (searches can contain patient
  names); Orthanc logs are de-identified; API errors never echo archive internals.

### AI and PHI minimization
- Only an allow-list of technical DICOM tags leaves the system (no names, IDs,
  dates, institutions, operators or free-text comments). Ages over 89 become
  "90+". Free text (clinical question, chat, prior reports) is scrubbed for
  names, dates, phone numbers, emails and IDs.
- Images are re-rendered (no DICOM headers), downscaled, and the top band is
  blacked out on modalities that often have burned-in text (US, XA, RF, SC...).
- In production, real AI calls stay disabled until `AI_BAA_CONFIRMED=true`
  records that a BAA / data processing agreement is in place.
- Per-user AI rate limit (`AI_RATE_PER_HOUR`); AI output is labeled decision
  support and is never a signed report.

### Audit (HIPAA 164.312(b), IHE ATNA)
- Every sign-in (success and failure), logout, session expiry, study search,
  view, upload, download, send, delete, report view/save/sign, AI request,
  user and DICOM-node change, and audit-log access is recorded with user, IP
  (not spoofable through `X-Forwarded-For`), time and outcome.
- **Tamper evidence**: rows are hash-chained (SHA-256). **Admin → Audit log →
  Verify integrity** checks the chain. On PostgreSQL a trigger rejects UPDATE,
  DELETE and TRUNCATE of the audit table.
- **ATNA forwarding**: set `AUDIT_SYSLOG_HOST` to send each event as a DICOM
  PS3.15 audit message over syslog with TLS (RFC 5424/5425) to your audit
  repository or SIEM, so a copy exists outside the application.
- CSV export for reviews; **privacy access report** per patient ID (who viewed
  that patient's studies) for HIPAA accounting of disclosures / GDPR access requests.

### Application security
- Input validation on every endpoint (pydantic, length limits, strict patterns);
  Orthanc resource ids are checked against path traversal.
- Uploads: size limit, zip-bomb and entry-count limits, only DICOM accepted.
- Deleting a study also purges derived AI analyses, AI chat and cached
  de-identified images (signed reports are kept as part of the medical record).
- Fail-closed production mode (`ENVIRONMENT=production`): the API refuses to
  start with example/weak secrets, non-HTTPS cookies or URLs, MFA off, AI mock
  mode, a weak bootstrap password or an idle timeout over 30 minutes. API docs
  are off in production.

### Containers and supply chain
- Non-root containers for web (uid 101) and API (uid 10001), `no-new-privileges`,
  all capabilities dropped, read-only root filesystem for the API, log rotation.
- CI ([security.yml](../.github/workflows/security.yml)) on every PR and weekly:
  pip-audit, npm audit, Bandit (SAST), gitleaks (secrets), hadolint
  (Dockerfiles), Grype (container image CVEs), and a check that production mode
  refuses the example config. Dependabot keeps dependencies and base images current.

## Production deployment

1. **Host**: a dedicated, patched Linux server or VM with full-disk encryption
   (see below), a host firewall, and time synchronization (NTP: audit
   timestamps and TOTP depend on it).
2. **Secrets**: `cp .env.example .env`, then set every secret to a fresh random
   value (`openssl rand -hex 32`): `POSTGRES_PASSWORD`, `ORTHANC_PASSWORD` (and
   `ORTHANC_BASIC_AUTH` to match), `JWT_SECRET`, `FIELD_ENCRYPTION_KEY`, a
   strong `ADMIN_PASSWORD`. Set `PUBLIC_URL=https://your-host`. `chmod 600 .env`.
   Prefer your secrets manager (Vault, AWS/Azure/GCP secret stores) to inject
   these variables instead of a file on disk.
3. **Certificates**: put the web certificate at `deploy/certs/web/tls.crt`
   and `tls.key`, and the DICOM certificate, key and your CA bundle at
   `deploy/certs/dicom/{tls.crt,tls.key,ca.crt}`. For a test setup:
   `./scripts/gen-certs.sh pacs.example.local`. Give each modality a client
   certificate from the same CA (`deploy/certs/clients/` has an example).
4. **Start**:
   ```bash
   docker compose -f docker-compose.yml -f docker-compose.tls.yml up -d --build
   ```
   This sets `ENVIRONMENT=production`, `COOKIE_SECURE=true` and `MFA_REQUIRED=true`.
   If the API exits at start, `docker compose logs api` lists what to fix.
5. **First sign-in**: change the bootstrap password, enroll MFA, then remove
   `ADMIN_PASSWORD` from `.env`. Create named accounts for every person (no
   shared accounts) with the least privileged role.
6. **DICOM**: register each modality and workstation (AE title + IP) in
   **Admin → DICOM nodes**; configure the modalities for DICOM TLS on port 2762.
7. **Audit**: point `AUDIT_SYSLOG_HOST` at your SIEM / ATNA repository
   (TLS on 6514 by default; `AUDIT_SYSLOG_CA_FILE` for a private CA). Review the
   audit log regularly and run **Verify integrity**.
8. **AI**: set `ANTHROPIC_API_KEY` and `AI_BAA_CONFIRMED=true` only after the
   agreement with the provider is signed (see COMPLIANCE.md).
9. **Backups**: schedule `scripts/backup.sh` (encrypted, see below) and copy
   the files off-site. Test a restore at least quarterly.

Behind an existing TLS-terminating load balancer, keep TLS from the balancer to
the `web` container (or a private network), and make sure the balancer
overwrites `X-Forwarded-For`.

### Encryption at rest
Orthanc stores DICOM files as plain files on the `orthanc-storage` volume, and
PostgreSQL stores data in `db-data`. Encrypt the disks that hold the Docker
volumes and backups:

- Bare metal / VM: LUKS (dm-crypt) on the data partition, keys in a TPM or
  your key management service.
- Cloud: encrypted volumes (AWS EBS/KMS, Azure Disk Encryption, GCP CMEK).
- Backups: `scripts/backup.sh` encrypts with AES-256 (PBKDF2, 600k iterations)
  using a passphrase file kept outside the backup location.

### Backups and restore
```bash
BACKUP_PASSPHRASE_FILE=/root/.pacs-backup-pass ./scripts/backup.sh     # nightly via cron/systemd timer
BACKUP_PASSPHRASE_FILE=/root/.pacs-backup-pass ./scripts/restore.sh backups/ai-pacs-<stamp>.tar.gz.enc
```
Backups contain PHI: store them encrypted, off-site, with access logging.
Retention defaults to 35 days (`BACKUP_KEEP_DAYS`).

### HL7 v2 (MLLP) orders
MLLP has no built-in encryption. When the HL7 listener is enabled, keep it
bound to localhost or a private interface (the default), restrict senders with
`HL7_ALLOWED_IPS`, and carry it over a VPN or a TLS tunnel (for example
stunnel or your interface engine's MLLP/TLS) between the RIS and the PACS.
Native MLLP over TLS is on the roadmap.

### Operating it safely
- Patch monthly: rebuild images (`docker compose build --pull`) and update
  Orthanc/PostgreSQL tags; merge Dependabot PRs after CI passes.
- Remove accounts of people who leave the same day (deactivate in Admin).
- Watch for: repeated `auth.login_failed`, `audit.verify` failures, unusual
  `study.download` / `study.send` volume.
- Renew web and DICOM certificates before they expire. `JWT_SECRET` only
  signs the 5-minute MFA sign-in step, so it can be rotated freely as long as
  `FIELD_ENCRYPTION_KEY` is set separately (otherwise the MFA key is derived
  from it). Changing `FIELD_ENCRYPTION_KEY` requires users to enroll MFA again.
  To sign one person out everywhere, use the user's "revoke sessions" admin action.
