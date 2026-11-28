# Security policy

## Reporting a vulnerability

Please do not open a public issue for security problems. Email the maintainer at yhsn50505@gmail.com with a description, reproduction steps and the affected version. You will get a reply within a few days.

## Supported versions

Only the latest 2.x release is supported.

## Scope

PharmaCore handles pharmacy sales, stock and staff data. Reports about authentication, role checks, data exposure, backup encryption, or the desktop installer are all in scope. Never include real patient or customer data in a report.

## Security controls overview

- JWT Bearer authentication with server-side token revocation and login throttling
- Strict Content-Security-Policy (hash-pinned inline scripts on Electron local pages) and baseline browser security headers (`X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`)
- Centralized RBAC (`backend/app/core/permissions.py`) and branch scoping
- Tamper-evident audit log chain and optional encrypted backups (`PHARMACORE_BACKUP_KEY`)

See [`docs/security-production.md`](docs/security-production.md) and [`docs/security/threat-model.md`](docs/security/threat-model.md) for deployment hardening.
