# Competitor Analysis — Egyptian and International Pharmacy Software

Supersedes §4 of [the software factory blueprint](../software-factory-blueprint.md), which was written without
sources. Everything here is either **observed** on a vendor page on the access date, or **vendor-claimed** and marked
as unverified. Nothing here has been independently tested on a live competitor product.

**Access date for every source below: 2026-11-27.** Marketing pages change; re-check before using a claim in a sales
conversation.

---

## 1. How to read the claims

| Label | Meaning |
| --- | --- |
| **Vendor claim (unverified)** | The vendor's own page says it. We did not test it, and no third party confirmed it. |
| **Observed** | A fact we read on the vendor's site that is hard to fake: a published price, a stated trial length, a support phone number, an explicit limitation they admit. |
| **Not found** | We looked at the fetched pages and did not see the capability. Absence on a marketing page is not proof of absence in the product. |
| **PharmaCore (tested)** | Our own behaviour, backed by a named test in the [traceability matrix](traceability-matrix.md). |

Two rules for anything downstream of this page:

1. Never quote a vendor claim as fact in sales material, a deck, or a support answer. Quote it as "X's page says",
   with the date.
2. A competitor's marketing page is not evidence about a competitor's reliability, data safety or legal compliance.

---

## 2. Market context

### Pharmacy count (sources disagree, so use a range)

| Figure | Source | Date |
| --- | --- | --- |
| 71,796 licensed pharmacies | Egyptian Drug Authority official, reported by Vetogate ([vetogate.com/5466207](https://www.vetogate.com/5466207)) | 2025-08-07 |
| 79,000 pharmacies | EDA head, reported by Egyin ([egyin.com](https://www.egyin.com/article/47908/)) | 2025-06-04 |
| ~82,000 licensed pharmacies | Cairo 24 quoting a Cairo pharmacists' syndicate official ([cairo24.com/2144861](https://www.cairo24.com/2144861)) | 2025-01-11 |
| ~72,000 working pharmacies at end-2025, after >6,000 left the market | General Pharmacies Division, Federation of Chambers of Commerce, in Al-Borsa ([alborsaanews.com](https://www.alborsaanews.com/2026/09/13/1991400)) | 2026-09-13 |
| 75-80% of pharmacies are independent (not chains) | Same Al-Borsa article | 2026-09-13 |

Planning takeaway: the addressable market is roughly 70-80k pharmacies, mostly independents, and the count is
shrinking under cost pressure. That favours a product that removes a cashier's daily pain (expiry loss, drawer
shortages) over one that adds an online store.

### Tax filing: why ETA is table stakes, not a feature

- **E-invoice (B2B)** is mandatory for all Egyptian taxpayers under the Minister of Finance decision 323/2022, with
  limited sovereign exemptions — the Tax Authority's own FAQ states this and separates it from e-receipt
  ([eta.gov.eg/ar/node/1381](https://eta.gov.eg/ar/node/1381)).
- **E-receipt (B2C)** requires two things: the taxpayer must already be in the e-invoice system, and a Tax Authority
  president decision must name them. The Authority states that a taxpayer must issue an e-invoice or e-receipt for
  every sale under the Unified Tax Procedures Law.
- Phase decisions keep arriving: decision **361/2025** is the first sub-phase of the ninth main phase, effective
  **15 November 2025** for the taxpayers listed in its annex
  ([eta.gov.eg announcement](https://eta.gov.eg/ar/news/sdwr-qrar-rqm-361-lsnt-2025-alkhas-balmrhlt-alfryt-alawly-mn-almrhlt-alryysyt-altast-lmnzwmt)).
- Egyptian outlets cover pharmacy onboarding steps into the e-invoice system
  ([almalnews.com](https://almalnews.com/2138997/), 2026-10-02), which is consistent with pharmacies being swept into
  the phases rather than exempt.

What this means for PharmaCore: the receipt the pharmacy prints must be the one it files. A pharmacy that has to
type sales into another program to satisfy ETA will not keep two programs. Our current state is payload + QR +
status only, with no submission client (gap G-01 in the matrix) — that is a **blocker for v1.0**, not a nice-to-have.

---

## 3. Vendor profiles

### 3.1 Eco Nozom (Egypt, econozom.com)

Fetched: [econozom.com/industries/pharmacies](https://econozom.com/industries/pharmacies/)

- Vendor claim (unverified): more than 500 active clients; first-year support included in the price.
- Vendor claim (unverified): "keeps working if the internet drops".
- Vendor claim (unverified): expiry tracking per batch, refusal of expired stock, alternative by active ingredient,
  cashier cannot edit price or see cost, shortage attributed to the shift owner, ETA and ZATCA-compatible.
- Observed: pricing is not published. They promise a quote within 24 business hours, priced by number of devices,
  branches and modules.
- Observed: they sell through a demo-first, human-led onboarding motion, not self-serve signup.

Read: the closest positioning to ours in Egypt — expiry + alternatives + shift accountability. Their pitch is
pharmacy-specific pain, not a generic ERP.

### 3.2 PharmaSync (Egypt, pharmasync.app)

Fetched: [pharmasync.app/en](https://pharmasync.app/en/)

- Observed: Windows desktop app, database on the pharmacy's main PC, "internet optional after setup", cloud used
  only for activation, updates, optional backup and cross-branch transfers.
- Observed: extra cashiers join the same local database over local Wi-Fi, including a phone POS. No cloud account
  per terminal.
- Observed: ETA e-receipt from the same program, with a choice of sending after each order or holding to the end of
  the day; unsent receipts collect on the daily return.
- Observed: WhatsApp chats are read and replied to inside the program, and the page states plainly that messages do
  not go through the official WhatsApp API.
- Observed: commission engine per employee, product or product group, with preview and proportional reduction on
  returns.
- Vendor claim (unverified): an AI assistant that reads the pharmacy's numbers and explains the manual steps, and
  explicitly does not edit sales, stock or settings.
- Not found: published pricing.

Read: **the most direct competitor.** Desktop, offline-first, LAN cashiers, ETA, WhatsApp, commissions. Our
differentiators against PharmaSync have to be concrete: blind drawer with variance reasons and handover, session
attribution per sale, payroll/attendance, and a permission matrix. Their commission engine is a capability we do not
have.

### 3.3 PharmaEdge (Egypt, pharmaedge.com)

Fetched: [pharmaedge.com](https://www.pharmaedge.com/)

- Observed: cloud, browser-based, 7-day free trial, "EGP local pricing".
- Observed pricing (published, so verifiable on the page): **Basic EGP 1,000/month or EGP 10,200/year** — 1 branch,
  5 users, unlimited devices; **Starter EGP 2,000/month or EGP 20,400/year** — 2 branches, 15 users, adds online
  store, multi-branch and "team, security & API". Yearly billing is stated as 15% cheaper. Founding pharmacies lock
  today's price while subscribed.
- Vendor claim (unverified): AI purchase-invoice capture from one to five phone photos, matched to the pharmacy's own
  items; insurance claims; loyalty, gift cards and WhatsApp refill reminders; "keeps selling offline".
- Observed: an API and an MCP server are advertised as connectors for other systems and AI assistants.

Read: they have already published the price anchor the market will compare us against, and they bundle an API. Their
weakness is the cloud dependency for a shop whose internet is not reliable; our weakness is that we cannot yet file
ETA receipts or capture supplier invoices by photo.

### 3.4 KanariRx (Egypt, kanarirx.com)

Fetched: [kanarirx.com](https://www.kanarirx.com/)

- Observed: cloud system for the Egyptian market with offline sales that sync back when the connection returns.
- Vendor claim (unverified): automatic medicine price updates, blocking sales below cost, a daily order suggestion
  built from the shortages book, actual consumption and best distributor price; ABC/XYZ analysis; a medical file per
  customer filled inside the invoice; branch transfers booked as purchase invoices rather than manual balance edits.
- Observed: a **Partner API v1 with scoped tokens per integration** covering stock, customers and reservations.

Read: they are the clearest proof that a scoped public API is now a normal expectation in this market, and their
"scoped tokens" wording matches the design in [our API proposal](public-api-design.md). They also have the live price
feed we lack.

### 3.5 dawaTech / دواتك (Saudi-first, selling into Egypt, dawatech.com)

Fetched: [dawatech.com/ar/pharmacy-software/egypt](https://dawatech.com/ar/pharmacy-software/egypt)

- Vendor claim (unverified): cloud ERP used by more than 2,000 pharmacies across Saudi Arabia, Egypt and Jordan.
- Observed: Arabic-first RTL, EGP per-branch billing, one live stock record shared by counter, shelf, supplier and
  ledger.
- Observed: regulatory reports in **EDA** format (Saudi Food and Drug Authority) with an audit trail.
- Observed: a supplier marketplace (dawaOrder) and a consumer app (dawaSearch) are stated to launch in Egypt in
  **Q1 2027**.
- Not found: published pricing for Egypt.

Read: a Gulf vendor entering Egypt with a marketplace play. Their EDA reporting is a Saudi requirement and not a
differentiator here; the marketplace is the threat if they own the supplier relationship.

### 3.6 Pharmafly (Egypt, pharmafly.com)

Fetched: [pharmafly.com/en/e-receipt-for-pharmacies](https://pharmafly.com/en/e-receipt-for-pharmacies)

- Observed: content-led positioning around e-receipt issuance from the POS, aimed at pharmacies that must file.
- Not found: feature depth beyond the e-receipt story on the fetched page.

Read: confirms ETA filing is being marketed as the headline capability by new entrants. It is a commodity claim by
2026, not a differentiator.

### 3.7 Belal Soft / Agyad Tech (Saudi Arabia, belalsoft.com)

Fetched: [belalsoft.com/en/programs](https://belalsoft.com/en/programs/)

- Observed: a Saudi software house (Agyad Tech, since 1989) with a pharmacy program and a library of self-published
  "best pharmacy software in Saudi Arabia 2025" comparison articles.
- Vendor claim (unverified): the blueprint's "DawaTech / Belal (SA)" pairing treats them as one benchmark; they are
  separate vendors with separate products.

Read: useful only as evidence of how this market ranks itself — vendors publish their own rankings. Do not treat any
of those rankings as independent.

### 3.8 PioneerRx (US, pioneerrx.com)

Fetched: [pioneerrx.com](https://www.pioneerrx.com/)

- Vendor claim (unverified): a complete pharmacy platform with integrated point of sale, mobile apps and configurable
  workflow; a dedicated support team per pharmacy with software, hardware and accounting specialists, staffed by
  certified pharmacy technicians; advanced reporting.
- Vendor claim (unverified): named Technology Partner of the Year by Flip the Pharmacy for two years.
- Not found: published pricing (US pharmacy software is quote-based).

Read: a benchmark for workflow and support model, not for the Egyptian market. Their clinical and adherence features
are the ceiling, not the floor.

### 3.9 Liberty Software (US, libertysoftware.com)

Fetched: [libertysoftware.com](https://www.libertysoftware.com/)

- Vendor claim (unverified): two-way patient text messaging, MedSync adherence automation, immunization workflow with
  registry reporting and a patient self-scheduling web tool.
- Vendor claim (unverified): "Clinical SmartCheck" alerts beyond drug-drug, dose and allergy checks — morphine
  equivalent dosing, pregnancy, age and lactation alerts.

**Correction to the blueprint:** the blueprint benchmarks "PioneerRx / Liberty (US)" and implies `libertysw.com`.
That domain is parked and for sale; the vendor's site is `libertysoftware.com`. A benchmark table that points at a
parked domain undermines the rest of the table.

---

## 4. Capability matrix

`Claimed` = the vendor's page says so (unverified). `Not found` = absent from the pages we fetched. `Tested` = ours,
with the test named in the [matrix](traceability-matrix.md).

| Capability | Eco Nozom | PharmaSync | PharmaEdge | KanariRx | dawaTech | PioneerRx / Liberty | PharmaCore |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Offline-first local database | Claimed | Claimed (explicit) | Claimed ("keeps selling offline") | Partial (offline sales, cloud sync) | No (cloud) | n/a (US hosted/local mix) | **Tested** — `test_offline_frontend`, sidecar tests |
| LAN multi-terminal on one local DB | Not found | Claimed | Not found | Not found | Not found | Not found | **Built, partial proof** (G-05) |
| Batch expiry + FEFO deduction | Claimed | Claimed | Claimed | Claimed | Claimed | Claimed | **Tested** — `test_units_and_purchases_export`, `test_expiry_*` |
| Blind drawer + variance reason + handover | Claimed (shortage under shift owner) | Not found | Claimed (shifts and drawers) | Claimed (shift close) | Claimed | Not found | **Tested** — 14 files, `test_drawer_*`, `test_shift_handover` |
| Shared-device PIN + per-sale attribution | Not found | Not found | Not found | Not found | Not found | Not found | **Tested** — `test_shared_device_sessions` (24) |
| HR: attendance, rota, advances, payroll | Not found (add-on) | Not found | Not found | Not found | Not found | Not found | **Tested** — 24 files, 128 tests |
| Alternatives by ingredient + strength | Claimed | Not found | Not found | Claimed (price/stock) | Not found | Claimed (generics) | **Tested, own branch only** (G-02) |
| Clinical DDI / allergy checks | Not found | Not found | Not found | Not found | Not found | Claimed (SmartCheck) | **Tested** — 10 DDI rules + chronic table |
| GS1 2D DataMatrix | Not found | Claimed (GS1 from pack) | Not found | Not found | Not found | Not found | **Partial** — POS only (G-03) |
| Shortage book + refill reminders | Claimed | Claimed (WhatsApp in-app) | Claimed (WhatsApp refill) | Claimed | Not found | Claimed (MedSync) | **Built** — `wa.me` link, no send (G-08) |
| ETA e-receipt filing | Claimed | Claimed (with offline hold) | Not stated on fetched page | Not found | EDA (Saudi) | n/a | **Partial** — payload/QR only (G-01) |
| Public API with scoped tokens | Not found | Not found | Claimed (API + MCP) | **Claimed (Partner API v1, scoped tokens)** | Not found | Not found | **Proposed** — [design](public-api-design.md), no code |
| Live medicine price feed | Not found | Not found | Not found | Claimed | Not found | n/a | Not built |
| Insurance claims | Not found | Not found | Claimed | Not found | Not found | Claimed | Not built |
| Online storefront | Not found | Not found | Claimed | Not found | Claimed (Q1 2027 in EG) | Claimed (appointments) | Not built |
| AI invoice capture from photos | Not found | Not found | Claimed | Not found | Not found | Not found | Not built |
| Arabic RTL + dark mode | Claimed (AR-first) | Claimed (Arabic UI) | Claimed (AR/EN) | Claimed (Arabic) | Claimed (Arabic-first) | No (English) | **Tested** — `test_error_i18n`, theme tokens |
| Published price | No (quote) | No (quote) | **Yes (EGP 1,000 / 2,000 per month)** | No (quote) | No (quote) | No (quote) | Owner decision D-06 |

---

## 5. Pricing benchmark

Only one competitor publishes Egyptian prices on the page we fetched:

| Plan | Monthly | Yearly | Included |
| --- | --- | --- | --- |
| PharmaEdge Basic | EGP 1,000 | EGP 10,200 | 1 branch, 5 users, unlimited devices, POS, stock and expiry, purchasing with AI capture, delivery, insurance, credit, accounting |
| PharmaEdge Starter | EGP 2,000 | EGP 20,400 | 2 branches, 15 users, adds online store, multi-branch, "team, security & API" |

Everything else is quote-based (Eco Nozom explicitly prices by devices, branches and modules). That means:

- A pharmacy owner's mental anchor is **around EGP 1,000-2,000 per month per pharmacy**, cloud, no install.
- Our desktop + LAN product carries installation and hardware support cost that a cloud product does not. Pricing
  has to justify that with offline reliability, local data ownership and hardware support — or match the anchor and
  make the money on setup and support.
- Do not publish a price until owner decision D-06. Competitor numbers above are a benchmark, not a recommendation.

---

## 6. Where PharmaCore actually stands

**We win on:**
- Offline-first **desktop + LAN multi-terminal** with a real local database — PharmaSync is the only Egyptian
  competitor making the same promise, and nobody else in this set does LAN on a local DB.
- **Drawer and shift discipline**: blind count, variance reason, handover, cash-out approval, owner-only reopen, all
  tested. Competitor pages mention shifts; none describe blind counting and handover.
- **Shared-device attribution**: every sale, expense and audit row carries a session, and a stale tab gets a `409`.
  We found no competitor claiming this.
- **HR built in**: attendance, rota with an overlap guard, advances, payroll with month lock and payslips. Competitors
  either do not have it or sell it as an add-on.

**We lose on (today):**
- **ETA filing** is marketing table stakes and we cannot submit (G-01).
- **Live price updates** and **distributor price feeds** (KanariRx claims both) — we cannot show a pharmacist the
  official price without an import.
- **Online storefront** and **insurance claims** (PharmaEdge, dawaTech, PioneerRx).
- **AI invoice capture** from supplier photos (PharmaEdge) — a real time saver at receiving.
- **Public API** — KanariRx and PharmaEdge already advertise one; we have a design and no code.
- **WhatsApp**: competitors read and reply inside their app; we produce a `wa.me` link.

**Where the market is going:** cloud-first vendors are adding offline selling (PharmaEdge, KanariRx) because Egyptian
connectivity forces it; the offline-first vendors are adding AI and WhatsApp. The gap closes from both sides, which is
why v0.9-v1.0 should be about the day-one blockers (ETA, catalog, hardware) and only then about parity features.

---

## 7. Sources

All accessed 2026-11-27.

- [econozom.com/industries/pharmacies](https://econozom.com/industries/pharmacies/) — Eco Nozom pharmacy page
- [pharmasync.app/en](https://pharmasync.app/en/) — PharmaSync
- [pharmaedge.com](https://www.pharmaedge.com/) — PharmaEdge (published EGP pricing)
- [kanarirx.com](https://www.kanarirx.com/) — KanariRx (Partner API v1)
- [dawatech.com/ar/pharmacy-software/egypt](https://dawatech.com/ar/pharmacy-software/egypt) — dawaTech Egypt page
- [pharmafly.com/en/e-receipt-for-pharmacies](https://pharmafly.com/en/e-receipt-for-pharmacies) — Pharmafly
- [belalsoft.com/en/programs](https://belalsoft.com/en/programs/) — Belal Soft / Agyad Tech
- [pioneerrx.com](https://www.pioneerrx.com/) — PioneerRx
- [libertysoftware.com](https://www.libertysoftware.com/) — Liberty Software (correct domain; `libertysw.com` is parked)
- [eta.gov.eg/ar/node/1381](https://eta.gov.eg/ar/node/1381) — ETA: conditions for joining e-invoice and e-receipt
- [eta.gov.eg decision 361/2025](https://eta.gov.eg/ar/news/sdwr-qrar-rqm-361-lsnt-2025-alkhas-balmrhlt-alfryt-alawly-mn-almrhlt-alryysyt-altast-lmnzwmt) — ninth main phase, first sub-phase
- [almalnews.com/2138997](https://almalnews.com/2138997/) — pharmacy e-invoice registration steps (2026-10-02)
- [vetogate.com/5466207](https://www.vetogate.com/5466207) — EDA licensed pharmacy count (2025-08-07)
- [egyin.com/article/47908](https://www.egyin.com/article/47908/) — EDA head on pharmacy count (2025-06-04)
- [cairo24.com/2144861](https://www.cairo24.com/2144861) — syndicate figure (2025-01-11)
- [alborsaanews.com](https://www.alborsaanews.com/2026/09/13/1991400) — working pharmacy count and independent share (2026-09-13)

Not fetched, so not used as evidence: dawaay.com, pharmacyplus.tech, amedra.net, pharmaclick.click, fekrasolution.com,
tawazunsoft.com, doseshq.com. They appeared in search results for the Egyptian market and are worth a pass when
pricing research starts.
