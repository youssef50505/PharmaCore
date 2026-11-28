# PharmaCore Roadmap

Split out of [the software factory blueprint](../software-factory-blueprint.md) on 2026-11-27 so the blueprint can
stay a specification and this page can carry dates. The blueprint keeps FR/NFR IDs and architecture; this page owns
sequencing, release scope and exit criteria.

**Product line:** PharmaCore Commercial Desktop (Electron + FastAPI + SQLite WAL / PostgreSQL 16).
**Market:** Egyptian community pharmacies first, then multi-branch chains in Egypt and the Gulf.
**Rule for this page:** a release ships when its exit criteria are met, not when the calendar says so. Dates below are
targets, and a missed target moves the date, not the criteria.

---

## 1. Where we are today (2026-11-27)

- Desktop shell exists: single instance, splash, tray, FastAPI sidecar supervisor, Local/LAN mode switch, silent
  80/58 mm printing with cash-drawer kick (`desktop/src/`).
- Backend is a modular monolith with 4 roles, branch isolation, money as `Numeric`, shifts with blind count,
  shared-device sessions, payroll, purchasing, finance, audit (`backend/app/modules/`).
- 939 backend test functions, 78 frontend test files, desktop Vitest, Playwright visual + e2e in CI.
- Traceability of every FR/NFR, including what is missing: [traceability matrix](traceability-matrix.md).
- Market position and competitor claims: [competitor analysis](competitor-analysis.md).

What that means for planning: the product is not a prototype. The remaining work is the last mile to a paying
pharmacy: real catalog data, real hardware, tax filing, and the things a shopkeeper notices on day one.

---

## 2. Releases

### v0.9 — Pilot Desktop (target: Sunday 2026-12-13, end of week 2)

A single-branch pharmacy can run a full day on one Windows PC with a thermal printer and a scanner.

**Scope**
- Desktop packaging: signed-or-unsigned `.exe`, first-run wizard, `%APPDATA%` data dir, auto-backup, tray, log bundle.
- Hardware: 80 mm receipt printing, cash-drawer kick, 1D/2D scanner input, offline behaviour when the network drops.
- Catalog: import a real Egyptian drug list (CSV), barcode + name + ingredient search, box/strip/tablet units.
- POS day cycle: open shift, sell, hold carts, returns, blind close with variance reason, daily closing slip.
- Safety net: backup now + restore drill on the pilot PC.

**Exit criteria**
- Pilot pharmacist completes a seeded day: 100 sales, 3 returns, 1 stocktake, 1 shift close with a variance reason,
  with no developer present.
- Restore from the pilot PC's own backup into a clean machine, verified by the pharmacist.
- Zero known data-loss bugs open; the audit log shows every sale, shift and permission change.

**Not in v0.9:** LAN multi-terminal, ETA submission, payroll PDFs on the pilot PC, public API.

### v1.0 — First paying pharmacy (target: Sunday 2027-01-10)

The pilot pharmacy converts to a paid licence and stops using its old program.

**Scope**
- LAN Multi-POS: one server PC + 2-3 terminals on the pharmacy's switch, mode switcher with health test, printer per
  terminal.
- Data migration: import items, prices, customers and opening balances from the pharmacy's previous system export.
- ETA e-receipt: certificate install, receipt submission, retry queue, QR on the printed receipt (closes G-01).
- Staff: attendance, rota, advances, monthly payroll with payslips, month lock.
- Owner pack: P&L, branch comparison, expiry report, owner KPI digest.

**Exit criteria**
- Two weeks of parallel running (old system + PharmaCore) with reconciled daily cash and stock value.
- ETA receipts accepted for 7 consecutive days, including one day with the internet down.
- Owner signs the go-live checklist in [operations/go-live-readiness.md](../operations/go-live-readiness.md).

### v1.1 — Multi-branch and compliance hardening (target: Sunday 2027-02-07)

A 2-5 branch owner runs every branch from one place.

**Scope**
- Cross-branch: transfers with FEFO, consolidated stock, per-branch P&L, branch comparison, sibling-branch stock in
  the alternatives drawer (closes G-02).
- Purchasing at scale: supplier statements, payables aging, price history, returns with credit notes across branches.
- GS1 in purchase receiving (closes G-03) and GS1 expiry guard on receiving.
- Performance proof: latency and concurrency gates in CI on seeded 50k-SKU / 500k-sale data (closes G-04, G-05).
- Security review pass: permission matrix audit, backup encryption keys, diagnostics redaction.

**Exit criteria**
- A 3-branch pilot runs one full month with per-branch close and consolidated reporting.
- CI fails on a latency or concurrency regression, not just on a wrong answer.

### v1.2 — Integrations and public API (target: Sunday 2027-03-07)

Other systems can read and write PharmaCore safely, and the pharmacy can connect what it already uses.

**Scope**
- Scoped API keys and `/api/v1` read/write surface per [the public API proposal](public-api-design.md) (owner approval
  first, then implementation).
- Webhooks: `sale.created`, `shift.closed`, `stock.low`, `shortage.created`.
- WhatsApp: outbound reminder queue with an explicit owner-controlled send, replacing today's click-to-chat link.
- Optional: distributor price/availability feed once a distributor partnership exists (see §5).

**Exit criteria**
- A third-party integration (accounting export or an e-commerce storefront) runs on API keys in production for a week.
- Every API call is attributable in the audit log to a key and a scope.

### v1.3 — Ecosystem (Q2 2027, not committed)

Candidates, in the order they earn their place: online storefront with delivery handoff, insurance claim capture,
AI purchase-invoice capture from photos, customer app with refill reminders, Saudi ZATCA variant. Each needs its own
business case; none is a promise yet.

---

## 3. How the blueprint's 3-week plan maps here

| Blueprint week | What it said | Where it landed |
| --- | --- | --- |
| Week 1 | Software factory modularization, PG16 hardening, dark mode, clinical guardrails, alternatives, GS1, shortage/refill radar, ETA queue, Electron packaging | Largely shipped before this roadmap; the leftovers are the gap register in the [matrix](traceability-matrix.md) (ETA submission, PO GS1, sibling-branch stock) |
| Week 2 | Seed catalog (~15-25k SKUs via CSV), pilot hardware (Xprinter/Epson, USB scanner, RJ11 drawer) | **v0.9** |
| Week 3 | `go_live_check.py --run-drill`, two pilot pharmacies in Cairo, ETA certificate | **v0.9 exit** for one pilot, **v1.0** for the second and for live ETA |

The blueprint compressed everything into three weeks because it counted engineering only. The roadmap adds the two
things that actually gate a pharmacy: a real day of use on real hardware, and two weeks of parallel running.

---

## 4. Workstreams

| Workstream | Owns | Current focus |
| --- | --- | --- |
| Desktop and hardware | Electron shell, printing, scanner, drawer, packaging, updates | v0.9 packaging, hardware checklist |
| Catalog and inventory | medicines, batches, units, expiry, stocktake, transfers | catalog import pipeline, PO GS1 |
| POS and shifts | sales, returns, drawer, closing | day-cycle hardening |
| Money and finance | P&L, expenses, supplier payments, accounting rules | reconciliation with pilot |
| HR and payroll | attendance, rota, advances, payroll, payslips | pilot payroll run |
| Compliance | ETA e-receipt, audit trail, data export | submission client (G-01) |
| Platform and ops | CI, migrations, backups, diagnostics, deployment | CI gates for perf/concurrency |
| Product docs | blueprint, roadmap, matrix, competitors, API design | this page set |

---

## 5. Dependencies and risks

| Risk | Impact | Mitigation | Owner |
| --- | --- | --- | --- |
| Real catalog data (names, barcodes, official prices) is not in the repo | POS is untestable on real packs; wrong price = wrong sale | Import pipeline + a validated CSV from the pilot pharmacy; never ship invented prices | Catalog lane |
| Hardware variance (printer models, drawer voltage, scanner keyboard modes) | Day-one support load | v0.9 hardware checklist on the pilot's actual devices; printer presets | Desktop lane |
| ETA certificate and taxpayer registration lag | Cannot legally file receipts | Start the certificate request at v0.9 kickoff; keep the offline queue honest meanwhile | Compliance |
| Windows code signing certificate cost | SmartScreen warnings scare buyers | Owner decision D-05; unsigned is acceptable for the pilot only | Owner |
| Distributor price feed needs a partnership | Competitors advertise live prices | Treat as v1.2 optional; publish "official price import" workflow instead | Product |
| Single-maintainer bottleneck on migrations and merges | Release slips | One migration per PR, renumber after pulling main, CI gate | Platform |

---

## 6. Owner decisions this roadmap needs

| # | Decision | Recommendation | Needed by |
| --- | --- | --- | --- |
| D-01 | Theme palette (the theme colour he picks) | Ship the current clinical teal + obsidian dark for the pilot; treat a repaint as v1.1 polish | v0.9 |
| D-02 | Public API: approve the design before any code | Approve [the proposal](public-api-design.md) with scoped keys and read-first scopes | v1.2 kickoff |
| D-03 | ETA: which entity files, and when the certificate is requested | Request the certificate now so v1.0 is not blocked | v0.9 |
| D-04 | Pilot pharmacy and who signs off the parallel run | Name one pharmacy and one signer; two pharmacies is v1.0 | v0.9 |
| D-05 | Windows code signing: buy a certificate or ship unsigned | Buy before the first paying customer; unsigned for the pilot | v1.0 |
| D-06 | Pricing and packaging (per branch? per terminal? support included?) | Anchor against published Egyptian cloud pricing (see [competitor page](competitor-analysis.md) §4) and price the desktop+LAN advantage above it | v1.0 |

---

## 7. Out of scope until it earns a business case

- Online storefront with delivery dispatch (competitors have it; we do not have delivery logistics).
- Insurance claim adjudication (Egyptian insurers each have their own process).
- AI capture of supplier invoices from phone photos.
- Live distributor price/availability feed (needs a partnership, not code).
- Cloud multi-tenant SaaS hosting (the desktop-first promise is the differentiator).
- Saudi ZATCA e-invoicing variant.

---

## 8. How to update this page

Change the release scope when a requirement moves between releases, and change a date only with a named reason.
Exit criteria are the contract: if a criterion is dropped, say which one and why in the PR body. Requirement IDs
point at the blueprint; coverage status points at the [traceability matrix](traceability-matrix.md). Keep the two
consistent in the same PR.
