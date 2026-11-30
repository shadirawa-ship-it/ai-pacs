# Security policy

## Reporting a vulnerability

Please do not open a public issue for security problems. Report them privately
through GitHub's **Security → Report a vulnerability** form on this repository.
Include steps to reproduce and the affected version or commit. You will get an
acknowledgement within 3 working days and a fix or mitigation plan within 30
days for confirmed issues.

Never include real patient data (PHI) in a report. Use the synthetic studies from
`scripts/generate_demo_dicom.py`.

## Supported versions

Security fixes are made on `main`. Deployments should track the latest release.

## More

- Security controls and deployment guide: [docs/SECURITY.md](docs/SECURITY.md)
- Compliance checklist: [docs/COMPLIANCE.md](docs/COMPLIANCE.md)
