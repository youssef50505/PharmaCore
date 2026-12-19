# PharmaCore documentation

Master index. Docs marked 📌 are **pinned**: code, tests, scripts or other root files reference their path,
so they stay at the `docs/` root until those references are updated.

- [How the factory works](FACTORY.md): issue to release, lanes, checks, releases (plain words)

## architecture/
- **Start here:** [Architecture in one page](architecture/README.md): the layers, what belongs in each, and where every kind of code lives
- [System architecture diagram](../ARCHITECTURE.md) & [Overview](architecture/overview.md): modular monolith, frontend layout, layering rules, add-a-module checklists
- [Backend architecture map](../backend/app/ARCHITECTURE_MAP.md), [Frontend architecture map](../frontend/src/ARCHITECTURE_MAP.md), & [Desktop architecture map](../desktop/src/ARCHITECTURE_MAP.md)
- [Original architecture notes](architecture/architecture.md), [API overview](architecture/api-overview.md)
- [Branch scoping](architecture/branch-scoping.md), [Concurrency and lost updates](architecture/concurrency-lost-updates.md)
- [Data integrity](architecture/data-integrity.md), [Timezone](architecture/timezone.md), [Network resilience](architecture/network-resilience.md)
- [Payroll month lock](architecture/payroll-month-lock.md), [Shifts and drawer](architecture/shifts-and-drawer.md)
- [Shared device mode](architecture/shared-device-mode.md), [Session attribution](architecture/session-attribution.md)
- [Catalog import and official price list](architecture/catalog-import.md)
- [Database load and search](architecture/database-load-and-search.md), [Backend i18n handoff](architecture/backend-i18n-handoff.md)
- 📌 [Architecture gaps (Arabic)](architecture-gaps.md), 📌 [Accounting rules](accounting-rules.md), 📌 [Shared-device sessions contract](shared-device-sessions-contract.md)
- 📌 [Database ERD](database-erd.md) ([.dot](database-erd.dot)), diagrams in [erd/](erd/)
- 📌 [Data export](data-export.md), 📌 [Migrations (Alembic)](migrations.md)

## operations/
- Setup: 📌 [Local setup and git flow](setup-local.md), [First-run checklist](operations/first-run-checklist.md), 📌 [Environment variables](env-vars.md), 📌 [Running the gates (TESTING)](TESTING.md)
- QA: 📌 [QA test plan and release gate](qa/test-plan.md) (what "tested" means, the release gate, defect severity)
- Pharmacy staff: 📌 [دليل الصيدلي — Arabic pharmacist user guide with screenshots](user-guide/README.md) (selling, returns, stock, shift close, backup)
- Releases: [Desktop release process, updates and code signing](operations/desktop-release.md)
- Desktop & Hardware: [Commercial desktop & hardware operations guide](operations/desktop-guide.md) (Electron modular core, PyInstaller zero-Python installer, Local vs LAN Multi-POS, thermal printers, ESC/POS cash drawer, GS1 2D scanners)
- Deployment: 📌 [Docker (PostgreSQL + HTTPS)](deployment-docker.md), 📌 [Vercel](deployment-vercel.md), 📌 [Production checklist](production-checklist.md), [PostgreSQL deploy prerequisites](operations/deploy-prerequisites.md) (pg_dump/pg_restore version, pg_trgm), [Production readiness](operations/production-readiness.md), [Go-live readiness](operations/go-live-readiness.md), [Pilot readiness](operations/pilot-readiness.md), [Pilot onboarding checklist](operations/pilot-onboarding-checklist.md)
- Backup and restore: 📌 [Restore drill](restore-drill.md)
- Licensing: [Offline signed license](licensing.md)
- Upgrade: [Changelog](operations/changelog.md), [Upgrade audit](reviews/upgrade-audit.md)
- Runtime: [System health](operations/system-health.md), [Diagnostics bundle](operations/diagnostics-bundle.md), [CI recovery](operations/ci-recovery.md), [Onboarding E2E](operations/onboarding-e2e.md)
- 📌 [Teammate handoff](teammate-handoff.md) (read by `backend/app/modules/platform/go_live.py`)

## security/
- [Roles and permissions](security/roles-and-permissions.md), [Login throttle](security/login-throttle.md), [Client IP](security/client-ip.md)
- 📌 [Security and production](security-production.md)
- Related: [Login throttle review](reviews/login-throttle-review.md)

## governance/
- 📌 [Owner decisions](OWNER-DECISIONS.md): the four open owner calls (LICENSE, code-signing certificate, default palette, ETA credentials) and what happens if they stay unanswered
- [Contributing](../CONTRIBUTING.md): branch, PR and CI rules, including the protected `main` checks

## product/
- [Features overview](product/features-overview.md), 📌 [Owner quick start](owner-quick-start.md) (linked from the in-app help)
- 📌 [Clinical dataset: pharmacist review](product/clinical-dataset-review.md) (generated; interaction, look-alike, allergy and condition rules with sources and sign-off sheet)
- [Software factory blueprint](product/software-factory-blueprint.md): FR/NFR, market benchmark and competitor analysis, desktop architecture
- [Roadmap](product/roadmap.md): releases v0.9 → v1.3, exit criteria, owner decision gates
- [FR/NFR traceability matrix](product/traceability-matrix.md): each requirement to module to test, plus the gap and drift registers
- [Competitor analysis](product/competitor-analysis.md): Egyptian and international vendors, vendor claims marked unverified
- [Public API design proposal](product/public-api-design.md): scoped API keys, awaiting owner approval before any code

## reviews/
- Area reviews (from the former `docs/review/`): [auth-security](reviews/auth-security.md), [backend-core](reviews/backend-core.md), [backend-hr-finance](reviews/backend-hr-finance.md), [docs-tooling-deploy](reviews/docs-tooling-deploy.md), [frontend-pages](reviews/frontend-pages.md), [frontend-shared](reviews/frontend-shared.md), [inventory-suppliers-purchases](reviews/inventory-suppliers-purchases.md), [mobile](reviews/mobile.md), [sales-pos-returns-shifts](reviews/sales-pos-returns-shifts.md), [tests](reviews/tests.md)
- 📌 [Migrations review](review/migrations.md) (cited by `backend/app/main.py` and migration files)
- [Resilience](reviews/resilience-review.md), [Search](reviews/search-review.md), [Data transfer](reviews/data-transfer-review.md), [Login throttle](reviews/login-throttle-review.md)
- [Frontend hygiene audit](reviews/frontend-hygiene-audit.md), [i18n leftovers](reviews/i18n-leftovers.md), [Repo completeness audit](reviews/repo-completeness-audit.md)
- 📌 [Performance review](performance-review.md), 📌 [Repo review](repo-review.md)

## compliance/
- [ETA e-receipt](compliance/eta-ereceipt.md): scope, builder, configuration, what the owner must supply, sandbox checks
- [EPTTS design](compliance/eptts-design.md): pharmacy track and trace, what EDA publishes, scan flow, owner decisions

## Assets
- [erd/](erd/): ERD images per area
- [screenshots/](screenshots/): UI screenshots used by the root README
