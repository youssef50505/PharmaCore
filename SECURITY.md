<<<<<<< HEAD
# Security Policy

## Supported Versions

| Version | Supported          |
| ------- | ------------------ |
| 1.x     | Yes                |
| < 1.0   | No                 |

## Reporting a Vulnerability

Please report security vulnerabilities by email to the maintainers. Do not open public issues.

## Security Architecture

- All authentication via JWT (HttpOnly, Secure, SameSite cookies)
- CSRF protection via Double-Submit Cookie pattern
- Content-Security-Policy headers for web
- Rate limiting on login endpoints

## Dependencies

All dependencies are pinned in requirements.txt / package.json. See `docs/architecture-gaps.md#security`.
=======
# Security policy

## Reporting a vulnerability

Please do not open a public issue for security problems. Email the maintainer at yhsn50505@gmail.com with a description, reproduction steps and the affected version. You will get a reply within a few days.

## Supported versions

Only the latest 2.x release is supported.

## Scope

PharmaCore handles pharmacy sales, stock and staff data. Reports about authentication, role checks, data exposure or the desktop installer are all in scope. Never include real patient or customer data in a report.
>>>>>>> origin/main
