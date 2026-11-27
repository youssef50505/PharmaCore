# Review checklist: mobile / responsive slice

There is no native mobile app in this repo. The mobile surface is the responsive React frontend (below the `lg` breakpoint), owned here for the Employees and Shifts pages plus the mobile touch-target pass.

| File | Reviewed | Findings | Status |
|---|---|---|---|
| frontend/src/pages/EmployeesPage.tsx | partial (lines 1-200 read fully, rest skimmed) | tap targets under 44px on mobile; `CONTRACT_TYPES` and `LEAVE_KINDS` rebuilt on every render; `lang === 'ar'` mixed with `ar` in `resetPin`; `resetPin` and `update` are not behind the submit guard (double click sends twice) | 44px fixed in #470; constants hoisted and `ar` used consistently in the refactor PR; submit guard on `resetPin`/`update` left open |
| frontend/src/pages/ShiftsPage.tsx | partial | tap targets under 44px (fixed #470); `fmtDT` never used (removed); `m_is_resp` renamed `isResponsible` | refactor PR |
| frontend/e2e/visual.spec.ts-snapshots/employees-mobile-ar-linux.png | n/a | baseline refreshed for 44px targets | #470 |
| hours-payroll mobile visual baseline | n/a | differs from current main by about 6% of pixels, HoursPage not touched by this slice | left: needs its owner to check whether the change is intended |

Not yet reviewed line by line: the rest of EmployeesPage (200-752), ShiftsPage body, HoursPage, ReportsPage, OwnerDigestPage (a11y/tap-target passes done earlier, see #270 to #284).
