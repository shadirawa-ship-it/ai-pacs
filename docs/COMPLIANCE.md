# Compliance checklist

**Read this first.** No software is "HIPAA certified" or "GDPR compliant" on its
own. Compliance is a property of the whole deployment: the software, the
servers it runs on, the contracts with vendors, and the organization's policies,
training and risk management. This checklist shows which requirements the AI
PACS code covers, which ones depend on how you deploy it, and which ones only
your organization can meet.

Legend: ✅ provided by the software · ⚙️ provided when deployed as described in
[SECURITY.md](SECURITY.md) · 🏥 organizational (your responsibility)

Last reviewed: 2026-11-30.

## Before go-live: organizational must-dos 🏥

- [ ] **Risk analysis** (HIPAA 164.308(a)(1)) and, under GDPR, a **DPIA**
      (Art. 35; required for large-scale health data and for AI-assisted processing).
- [ ] **BAA with Anthropic** (HIPAA) / **data processing agreement** (GDPR Art. 28)
      before any real study is sent to the AI, and confirm zero-data-retention
      terms if your policy requires them. Then set `AI_BAA_CONFIRMED=true`.
      Even though the app de-identifies data, burned-in text on images can slip
      through masking, so treat AI traffic as PHI.
- [ ] BAAs / DPAs with every other vendor that can touch PHI: hosting/cloud,
      backup storage, SIEM, email/webhook receiver.
- [ ] International transfers (GDPR Chapter V): if the AI provider or hosting is
      outside the EEA, use an adequacy decision or SCCs plus a transfer assessment.
- [ ] Written policies: access control, acceptable use, password/MFA, incident
      response, breach notification, backup and disaster recovery, data retention,
      device and media disposal, change management.
- [ ] Workforce security training and a sanctions policy; named security and privacy officers (DPO where GDPR requires one).
- [ ] Record of processing activities (GDPR Art. 30); privacy notice to patients covering AI use (Art. 13/14).
- [ ] Data retention schedule for images, reports and audit logs that meets local medical-records law (HIPAA documentation: 6 years).
- [ ] Clinical/regulatory review of the AI feature: in many jurisdictions AI
      that suggests findings is medical device software (FDA, EU MDR, UK MHRA).
      The app labels AI output as decision support that a radiologist must
      verify, but that label alone does not settle regulatory status. The EU AI Act
      treats medical AI as high risk.
- [ ] Penetration test of the deployed system before go-live, then yearly.

## HIPAA Security Rule (45 CFR Part 164, Subpart C)

| Requirement | Status | How |
|---|---|---|
| 164.308(a)(1) Risk analysis and management | 🏥 | Use this checklist and SECURITY.md as inputs |
| 164.308(a)(1)(ii)(D) Information system activity review | ✅ ⚙️ | Audit log UI, CSV export, ATNA forwarding to SIEM; 🏥 someone must review it regularly |
| 164.308(a)(3)–(4) Workforce access, authorization | ✅ 🏥 | Roles (viewer/technologist/radiologist/admin), admin-only user management; 🏥 approval process |
| 164.308(a)(4)(ii)(C) Access modification / termination | ✅ | Deactivating a user or changing a role revokes their sessions immediately |
| 164.308(a)(5)(ii)(C) Log-in monitoring | ✅ | Failed sign-ins audited with IP; lockout after 5 failures |
| 164.308(a)(5)(ii)(D) Password management | ✅ | 12+ chars, blocklist, bcrypt, temporary passwords must be changed, self-service change |
| 164.308(a)(6) Security incident procedures | 🏥 ✅ | Audit trail and hash-chain verification support investigations; 🏥 incident response plan |
| 164.308(a)(7) Contingency plan (backup, DR) | ⚙️ 🏥 | Encrypted `scripts/backup.sh` / `restore.sh`; 🏥 off-site copies, restore tests, DR plan |
| 164.308(b) Business associate contracts | 🏥 | Anthropic, hosting, backups, SIEM |
| 164.310 Physical safeguards (facility, workstation, device/media) | 🏥 | Data center controls, screen privacy, media disposal; ✅ automatic logoff helps workstation security |
| 164.312(a)(1) Access control | ✅ | Authentication on every endpoint, RBAC, viewer gated by session |
| 164.312(a)(2)(i) Unique user identification | ✅ 🏥 | Per-person accounts, email-unique; 🏥 no shared accounts |
| 164.312(a)(2)(ii) Emergency access procedure | 🏥 | Keep a sealed break-glass admin account (with MFA) and a written procedure |
| 164.312(a)(2)(iii) Automatic logoff | ✅ | 15-minute idle timeout, server-enforced, screen clears in the browser |
| 164.312(a)(2)(iv) Encryption and decryption (at rest) | ⚙️ | Full-disk/volume encryption (SECURITY.md); encrypted backups; MFA secrets AES-256-GCM in the DB |
| 164.312(b) Audit controls | ✅ ⚙️ | Hash-chained, append-only audit log; ATNA syslog export |
| 164.312(c) Integrity | ✅ | Signed reports cannot be edited; audit chain detects tampering; Orthanc does not overwrite instances |
| 164.312(d) Person or entity authentication | ✅ ⚙️ | Passwords + TOTP MFA (required in production); DICOM nodes authenticated by AE title + IP, and by client certificate with DICOM TLS |
| 164.312(e) Transmission security | ⚙️ | HTTPS TLS 1.2/1.3 + HSTS; DICOM TLS with mutual auth; HTTPS to AI provider; TLS syslog. 🏥 HL7 MLLP over VPN/TLS tunnel |
| 164.514 De-identification (for AI use) | ✅ | Allow-list of technical tags, free-text scrubbing, burned-in text masking, ages 90+ grouped |
| 164.528 Accounting of disclosures | ✅ | Admin → privacy access report per patient ID |
| 164.530(j) Documentation retention (6 years) | 🏥 ⚙️ | Retain audit logs and policies; forward to SIEM with matching retention |

## GDPR (health data is special-category data, Art. 9)

| Article | Status | How |
|---|---|---|
| Art. 5(1)(c) Data minimization | ✅ | Only de-identified technical data goes to the AI; access logs omit search queries; webhooks carry no identifiers |
| Art. 5(1)(e) Storage limitation | 🏥 ✅ | 🏥 retention schedule; ✅ deleting a study purges derived AI data and caches |
| Art. 5(1)(f), Art. 32 Security of processing | ✅ ⚙️ | Encryption in transit and at rest, MFA, RBAC, audit, backups, regular testing in CI |
| Art. 9 Lawful basis for health data | 🏥 | Usually Art. 9(2)(h) (provision of health care) under national law |
| Art. 15 Right of access | ✅ 🏥 | Study download; privacy access report shows who accessed the patient's data |
| Art. 16 Rectification | 🏥 ✅ | Report addenda; demographic fixes come from the RIS/HIS |
| Art. 17 Erasure | ✅ 🏥 | Admin study delete (with derived-data purge); 🏥 medical-records retention law usually overrides erasure |
| Art. 22 Automated decisions | ✅ | AI never decides: output is a draft that a radiologist must review and sign |
| Art. 25 Data protection by design and default | ✅ | Secure defaults: unregistered DICOM senders refused, MFA and HTTPS enforced in production, AI off until a DPA is confirmed |
| Art. 28 Processors | 🏥 | DPAs with Anthropic, hosting and other processors |
| Art. 30 Records of processing | 🏥 | |
| Art. 33–34 Breach notification (72 h) | 🏥 ✅ | Audit trail and SIEM forwarding support detection and scoping |
| Art. 35 DPIA | 🏥 | |
| Chapter V International transfers | 🏥 | SCCs / adequacy for non-EEA processors |

## OWASP Top 10 (2025)

| Risk | Status | Controls |
|---|---|---|
| A01 Broken Access Control | ✅ | Role checks on every route, nginx `auth_request` for viewer and DICOMweb with write-role check, admin-only user/audit/privacy APIs, path-traversal guard on archive ids |
| A02 Security Misconfiguration | ✅ ⚙️ | Fail-closed production mode, API docs off in production, hardened Orthanc options, security headers, hadolint in CI |
| A03 Software Supply Chain Failures | ✅ | Pinned dependencies, Dependabot, pip-audit, npm audit, Grype image scan, gitleaks |
| A04 Cryptographic Failures | ✅ ⚙️ | TLS 1.2/1.3 only, HSTS, bcrypt, AES-256-GCM for stored secrets, SHA-256 session-token hashes, `__Host-` Secure cookies |
| A05 Injection | ✅ | SQLAlchemy ORM (parameterized), pydantic validation, React output escaping and strict CSP, CSV formula neutralization in exports |
| A06 Insecure Design | ✅ 🏥 | Threat-driven design documented here; 🏥 threat modeling for new features |
| A07 Authentication Failures | ✅ | MFA, lockout, rate limiting, generic errors, session revocation, idle/absolute timeouts, no credentials in URLs |
| A08 Software or Data Integrity Failures | ✅ | Hash-chained append-only audit log, immutable signed reports, CI on every change |
| A09 Logging and Alerting Failures | ✅ ⚙️ | Comprehensive audit events with outcome, ATNA/SIEM forwarding; 🏥 alerting rules in your SIEM |
| A10 Mishandling of Exceptional Conditions | ✅ | Generic client errors (details server-side only), AI failures recorded without crashing, upload errors contained |

## OWASP ASVS 4.0 (Level 2 target) – summary

| Chapter | Status | Notes |
|---|---|---|
| V1 Architecture | ✅ | Segmented networks, least-privilege containers, documented data flows |
| V2 Authentication | ✅ | 2.1 password rules (12+, blocklist, 64+ allowed), 2.2 anti-automation and lockout, 2.4 bcrypt, 2.7/2.8 TOTP with replay protection, 2.5 recovery codes |
| V3 Session management | ✅ | Opaque tokens, revocation on logout/password change, idle 15 min, absolute 10 h, `HttpOnly`/`Secure`/`SameSite=Strict`/`__Host-` |
| V4 Access control | ✅ | Server-side RBAC on every request, deny by default |
| V5 Validation and encoding | ✅ | Pydantic schemas and length limits, CSP, output escaping |
| V6 Stored cryptography | ✅ | AES-256-GCM via `cryptography`, keys from environment / secrets manager |
| V7 Error handling and logging | ✅ | No stack traces or internals to clients; security events audited; no PHI in access logs |
| V8 Data protection | ✅ | `Cache-Control: no-store` on API, PHI minimization to third parties |
| V9 Communications | ⚙️ | TLS 1.2+ everywhere in the TLS overlay |
| V10 Malicious code | ✅ | SAST and dependency scanning in CI |
| V12 Files and resources | ✅ | Upload size, zip-bomb and type checks |
| V13 API | ✅ | Same-origin only (no CORS), JSON content types, method restrictions |
| V14 Configuration | ✅ ⚙️ | Hardened headers, fail-closed config, unprivileged containers |

## DICOM, HL7 and IHE

| Standard / profile | Status | How |
|---|---|---|
| DICOM PS3.15 Secure transport (BCP 195 TLS profile) | ⚙️ | Orthanc DICOM TLS, TLS 1.2+, mutual authentication (`docker-compose.tls.yml`) |
| DICOM node authentication | ✅ | Registered nodes only, AE title + IP checked, called AE title checked, query/retrieve opt-in per node |
| DICOM PS3.15 Annex A audit messages | ✅ | Events encoded as DICOM audit message XML (event IDs 110100–110114) |
| IHE ATNA – Audit Trail | ✅ ⚙️ | Syslog RFC 5424 over TLS RFC 5425 to an audit record repository (`AUDIT_SYSLOG_HOST`) |
| IHE ATNA – Node Authentication | ⚙️ | Mutual TLS for DICOM (client certificates); HTTPS server certificate for the web |
| IHE Consistent Time | 🏥 | Run NTP on the host (needed for audit and MFA) |
| DICOMweb security | ✅ | Session-gated, write role enforced, DELETE/PUT blocked, Orthanc credentials never exposed |
| HL7 v2 MLLP (orders feature) | 🏥 ⚙️ | No native encryption in MLLP: bind to localhost/private interface, `HL7_ALLOWED_IPS`, VPN or TLS tunnel. Native MLLP/TLS is on the roadmap |
| FHIR (orders feature) | ⚙️ | Over HTTPS with an integration API key |

## Known gaps and roadmap

- Single sign-on (SAML/OIDC with the hospital identity provider) is not built
  yet; MFA is TOTP in the app.
- Native MLLP over TLS for HL7 (use a tunnel or interface engine until then).
- Orthanc does not encrypt DICOM files itself: rely on disk/volume encryption.
- Rate limits and the audit-chain lock are per process: run one API replica,
  or move rate limiting to nginx/Redis before scaling out.
- Break-glass (emergency access) workflow is a procedure, not a feature.
- Database roles: the app's DB user owns the audit table and could drop the
  trigger. ATNA forwarding to an external repository is the control that keeps
  a copy outside the app's reach.
