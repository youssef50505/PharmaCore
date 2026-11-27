# Search review (Arabic text, wildcards, races, scale)

Scope: every search box and search endpoint. Findings for medicines, customers and POS are in `docs/teammate-handoff.md` (search section). Nothing there was changed.

## What was found and fixed
| Where | Problem (reproduced by a test first) | Fix |
|---|---|---|
| Audit log `q` (`admin.py`) | `%` and `_` typed by a person act as LIKE wildcards: "50%" matched "500", "ref_1" matched "refX1". | `escape_like` + `escape="\\"` (`app/search.py`). |
| Audit log `q` | Digits typed in Arabic-Indic form (١٢٣) never match stored ASCII digits. | `normalize_query` converts Arabic-Indic and Persian digits. |
| Audit log `q` | A blank query (spaces) filtered on "%   %" instead of meaning "no filter". Double spaces broke matches. | `normalize_query` trims and collapses spaces. |
| Finance expense search (client) | Plain `toLowerCase().includes()`: typing "ايجار" did not find "إيجار". | `frontend/src/searchText.ts` (`matchesSearch`), used by the finance box. |
| Audit log page (client) | A slow older response (previous filter) could overwrite the newer list, and "load more" could append rows of the old filter. | A load counter: only the newest load may set state; "load more" is dropped if filters changed. |

## Research and decisions
- **Arabic normalization.** Common practice (Algolia docs, Elasticsearch-style analyzers, Arabic search guides) is to normalize both the stored text and the query the same way: strip tashkeel and tatweel, unify alef forms (أ إ آ to ا), map digits. Sources: https://www.algolia.com/doc/guides/managing-results/optimize-search-results/handling-natural-languages-nlp/in-depth/normalization , https://apex.sy/en/blog/arabic-search-guide , https://broadrouter.com/blog/arabic-text-normalization-search/ . The same sources say `ى/ي`, `ة/ه` and hamza seats (ؤ ئ) are riskier because they can change meaning. Decision: the client matcher does fold them, because a person typing a search on a phone keyboard mixes them constantly and a wrong extra hit costs less than a missed one. Whole words are never rewritten for display, only compared. If a page wants the stricter mode, pass the strict flag later (not needed yet).
- **LIKE wildcards.** SQLAlchemy 2.0 has `contains(..., autoescape=True)` and `icontains`, which escape `%`, `_` and the escape character (https://docs.sqlalchemy.org/en/20/core/sqlelement.html). The repo pins 2.0.40, so `icontains(autoescape=True)` could replace the helper. The explicit helper was kept: it also normalizes digits and spaces in one place and behaves the same on SQLite and Postgres.
- **Server-side Arabic letter folding was not added.** Stored text keeps its original spelling and SQLite/Postgres `ILIKE` cannot fold alef/yaa in a column without either a second normalized column (migration, stored data change) or an expression index. That needs owner approval, see below.
- **Scale.** `ILIKE '%x%'` cannot use a normal B-tree index. PostgreSQL's `pg_trgm` GIN index supports it (https://www.postgresql.org/docs/current/pgtrgm.html). The audit table is the only growing non-teammate table that is searched this way; it is capped per request (`limit` up to 20000, page size in the UI). No index was added because that is a migration.
- **Races.** Out-of-order responses are a known search-box bug, fixed by aborting the old request or ignoring responses that are not the newest (https://reactperf.dev/articles/abort-controller/ , https://genclass.dev/guides/stale-responses-out-of-order). The audit page uses the second form: it also protects the "load more" append, which aborting alone would not. The audit search runs on Enter or button, not per keystroke, so no debounce is needed there.

## Open decisions for the owner
1. Add `pg_trgm` GIN indexes on the audit `details` column (Postgres only) once the table is large. Migration.
2. If server search should find "احمد" for "أحمد" in names, add a normalized search column to the searched tables. Stored-data change.
