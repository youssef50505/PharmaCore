# Insurance accounts: UI test cases (Arabic and English)

The page under test is **Insurance Accounts** (`#/insurance`, `frontend/src/modules/finance/pages/InsurancePage.tsx`),
backed by `backend/app/modules/pos/api/insurance_api.py` and the rules in `insurance_service.py`.

- **Owner of this document:** QA (test-case writer). IDs are stable: a case is retired, never renumbered.
- **Scope of this pass:** what a person actually sees and clicks, in Arabic (RTL) and English (LTR), at 1440x900
  and at 390x844, in light and dark mode. Money rules, API contracts and role gates are covered by the backend suites
  (`test_insurance_accounts.py`, `test_insurance_edges.py`, `test_ledger_insurance_receivables.py`).
- **How it was run:** the app started locally from this branch (demo data, `admin`/`admin123`), driven with Playwright
  against a real Chrome, screenshots captured at each step. Screenshots are named `ins-*`, `fix-*` in the run output.
- **Roles:** only the owner (`admin`) can open the page (finance is owner-only).

## 1. Loading the page

| ID | Case | Type | State |
| --- | --- | --- | --- |
| TC-INS-001 | The page opens in Arabic with `dir="rtl"`, the Arabic title "التأمين وحسابات الشركات" and Arabic form labels | UI-AR | pass |
| TC-INS-002 | The page opens in English with `dir="ltr"`, the English title and English column headers | UI-EN | pass |
| TC-INS-003 | With no companies the list shows "مفيش شركات تأمين لسه." / "No insurance companies yet." and no table | UI-AR, UI-EN | pass |
| TC-INS-004 | A failed companies request shows the load-error panel with a retry, not an empty table | UI | open (not exercised) |
| TC-INS-005 | No console errors while moving through the page in either language | UI-AR, UI-EN | pass |

## 2. Adding and editing a company

| ID | Case | Type | State |
| --- | --- | --- | --- |
| TC-INS-006 | A company added from the Arabic form appears in the table with its Arabic name and coverage | UI-AR | pass |
| TC-INS-007 | An empty English name is refused with the Arabic error toast and nothing is written | UI-AR | pass |
| TC-INS-008 | A coverage of 150 is refused with the same toast | UI-AR | pass |
| TC-INS-009 | Edit fills the form with the company values and the submit button becomes "حفظ التعديلات" / "Save changes" | UI-AR | pass |
| TC-INS-010 | Cancel clears the form and returns the button to "إضافة شركة" / "Add company" | UI-AR | pass |
| TC-INS-011 | Deactivate flips the row to "موقوفة" / "Inactive" and dims it; Activate flips it back | UI-AR | pass |
| TC-INS-012 | The contact person and the phone stay two separate, spaced pieces in both directions (they used to run together as "أحمد فؤاد0223456789") | UI-AR, UI-EN | fixed in this change |

## 3. The company statement

| ID | Case | Type | State |
| --- | --- | --- | --- |
| TC-INS-013 | "كشف الحساب" / "Statement" opens the statement panel under the table with the four totals and, with no claims, "مفيش مطالبات لسه." | UI-AR, UI-EN | pass |
| TC-INS-014 | The row button of the open company reports `aria-expanded="true"` and is highlighted, so it is clear which statement is shown | UI-AR, UI-EN | fixed in this change |
| TC-INS-015 | Clicking the open company's own button again keeps the statement (it used to blank the panel with no way back) | UI-AR | fixed in this change |
| TC-INS-016 | A Close button dismisses the statement and the row button returns to `aria-expanded="false"` | UI-AR, UI-EN | fixed in this change |
| TC-INS-017 | Opening a different company replaces the statement and its header shows that company | UI-AR | pass |
| TC-INS-018 | A typed amount, reference or note is cleared when another company is opened (it used to carry over and could be posted to the wrong company) | UI-AR | fixed in this change |
| TC-INS-019 | Editing the company whose statement is open refreshes the statement header with the new name | UI | fixed in this change (covered by code, not asserted in a UI case) |
| TC-INS-020 | Amounts render as Arabic-Indic digits with "ج.م" in Arabic and "EGP" in English, right-aligned in RTL | UI-AR, UI-EN | pass |
| TC-INS-021 | Dates and payment methods are localized, not raw ISO dates and raw `bank`/`cash`/`cheque` codes | UI | covered by PR #429, not by this change |

## 4. Recording a payment

| ID | Case | Type | State |
| --- | --- | --- | --- |
| TC-INS-022 | An amount above the outstanding balance is refused with "المبلغ أكبر من المستحق على الشركة." and nothing is written | UI-AR | pass |
| TC-INS-023 | A zero or blank amount is refused with "اكتب المبلغ المستلم." | UI-AR | pass |
| TC-INS-024 | A valid amount asks for confirmation, posts, shows "تم تسجيل الدفعة", clears the form and refreshes the statement | UI-AR | pass |
| TC-INS-025 | Arabic-Indic digits in the amount and coverage fields are accepted | UI | covered by PR #429, not by this change |
| TC-INS-026 | The Record payment button stays enabled when nothing is owed; the click answers with the "more than the company owes" error | UI-AR | open (behaviour is correct but not friendly) |

## 5. Layout, direction and theme

| ID | Case | Type | State |
| --- | --- | --- | --- |
| TC-INS-027 | At 1440x900 the table, the statement totals and the payment form fit without horizontal scrolling in both languages | UI-AR, UI-EN | pass |
| TC-INS-028 | At 390x844 the form stacks to one column and the table scrolls inside its card instead of breaking the page | UI-AR, UI-EN | pass |
| TC-INS-029 | Dark mode keeps the form inputs, the table, the statement cards and the toasts readable | UI-AR | pass |
| TC-INS-030 | The actions column has an accessible name ("إجراءات" / "Actions") instead of an empty header cell | UI-AR, UI-EN | fixed in this change |
| TC-INS-031 | A very long company name or contact does not push the action buttons out of the row | UI | open (not exercised) |
| TC-INS-032 | A company list longer than a screen has a way to find one (search or filter) | UI | open (feature gap, not a defect) |
