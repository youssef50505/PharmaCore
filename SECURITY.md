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
