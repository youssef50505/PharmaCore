# Visual QA sweep

`visual-sweep.mjs` logs in as each seeded demo role and screenshots every page
outside the medicines/inventory/POS/customers areas, in English and Arabic,
recording console errors, page errors and failed API calls along the way.

## Run it

Terminal 1 (backend, demo data):

    cd backend && PHARMACORE_DEMO_DATA=1 python3 -m uvicorn app.main:app --port 8000

Terminal 2 (frontend dev server, proxies /api):

    cd frontend && npm run dev

Terminal 3:

    cd frontend
    node qa/visual-sweep.mjs                 # all roles, all pages
    node qa/visual-sweep.mjs admin           # one role
    node qa/visual-sweep.mjs admin finance,reports   # specific pages
    QA_VIEWPORT=375x812 node qa/visual-sweep.mjs     # mobile viewport
    QA_A11Y=1 node qa/visual-sweep.mjs               # + axe-core WCAG 2 A/AA scan per page

Output goes to `QA_OUT` (default `./qa-shots`): one PNG per page per language
under `<role>/`, plus a `report-*.json` listing console/page/API problems per
page.

Note: use `fullPage: false` or a longer settle wait when judging charts -
Playwright's full-page capture resizes the viewport, which restarts Recharts
grow animations and can make bars look empty.
