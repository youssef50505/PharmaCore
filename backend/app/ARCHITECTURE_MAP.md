# Backend Architecture Map (Domain-Driven Modular Monolith)

```
backend/app/
  __init__.py
  main.py                     FastAPI app factory, CORS/security headers, lifespan & middleware
  api/
    router_registry.py        Single canonical list of all mounted routers & dependencies
    core.py, operations.py    Legacy router aggregators delegating to modular routers
  core/                       Cross-cutting infrastructure & security (never imports modules/)
    access.py, attribution.py, audit_integrity.py, clock.py, concurrency.py, config_checks.py,
    database.py, db_availability.py, db_constraints.py, envvars.py, error_codes.py, errors.py,
    guards.py, i18n.py, idempotency.py, logging_setup.py, migration_helpers.py, monthcheck.py,
    permissions.py, requestctx.py, schema_guard.py, security.py
  shared/                     Shared domain helpers & assets (never imports modules/)
    dedupe.py, fonts/, pagination.py, search.py, search_indexes.py, services.py
  models/                     Domain-split SQLAlchemy ORM models (re-exported via __init__.py)
    base.py, org_users.py, catalog_inventory.py, eptts.py, eta_outbox.py, purchasing.py,
    sales_pos.py, finance_shifts.py, hr_payroll.py, system_audit.py
  schemas/                    Domain-split Pydantic v2 schemas (re-exported via __init__.py)
    common.py, auth_users.py, catalog_inventory.py, sales_customers.py,
    purchasing_finance.py, hr.py, platform.py
  modules/<domain>/           Bounded business domains (api/ routers + domain logic)
    auth/         api/{auth_api,sessions_api,quick_switch,setup}.py + {sessions,session_hooks}.py
    catalog/      api/{medicines_api,clinical_api,catalog_import_api}.py + {gs1,clinical,clinical_dataset}.py + importing/
    inventory/    api/{inventory_api,branches,shortages}.py + {branch_service,shortage_service,stock_service}.py
    pos/          api/{pos_sales_api,returns,shifts,daily_closing}.py + {cash_out,returns_service,sales_service,shift_lifecycle,shift_read_model}.py
    purchasing/   api/{suppliers_api,purchases_api}.py + {purchases_service,suppliers_service}.py
    customers/    api/customers_api.py + {customers_schemas,customers_service}.py
    eptts/        api/eptts_api.py + {gs1,service}.py (GS1 track-and-trace)
    finance/      api/{finance_api,einvoice_api}.py + {accounting,einvoice*,finance_service}.py
    hr/           api/{users,attendance,attendance_report,session_hours_router,leaves,advances,rota}.py + {advance_service,attendance_service,attendance_report_service,rota_service,session_hours,payslip}.py
    analytics/    api/{dashboard_api,reports,report_extras,owner_kpi}.py + {dashboard_service,reports_service,report_export}.py
    platform/     api/{settings_api,notifications,audit,backup_api,system_status_router,data_export_router}.py + {settings_rules,alerts,backups,diagnostics,pg_restore_errors,system_status,data_export,integrity,go_live,safe_upgrade,seed,licensing}.py
```

## Layers inside a module (routers are thin)

```
modules/<domain>/api/<x>_api.py     HTTP only: path, status, Depends, response model; one call into the service
modules/<domain>/<x>_service.py     business rules, queries, transactions; raises ApiError(status, code, detail)
modules/<domain>/<x>_schemas.py     request bodies the router and the service both need
core/errors.py + core/error_codes.py  the single error envelope {detail, code, request_id} and the code table
core/access.py                      guards shared by several routers (require_page, require_own_branch)
```

Rules (checked by `tests/test_service_layering.py` and `tests/test_error_envelope.py`): routers under 500 lines and
without `db.query/add/commit`, no service imports a router package, services raise `ApiError` with a code listed in
`core/error_codes.py` and documented in `docs/architecture/api-overview.md`. `app/api/core.py` and `operations.py` only
compose routers; import symbols from the real module. Shifts: `pos/shift_read_model.py` (figures and slips),
`pos/shift_lifecycle.py`, `pos/cash_out.py`.

## Module Mapping Table (Old -> New)

| Previous Location | New Modular Location |
|---|---|
| `app/database.py`, `db_constraints.py`, `concurrency.py`, `clock.py`, `envvars.py`, `config_checks.py`, `logging_setup.py`, `requestctx.py`, `errors.py`, `i18n.py`, `idempotency.py`, `monthcheck.py`, `migration_helpers.py`, `security.py`, `permissions.py`, `guards.py`, `attribution.py` | `app/core/*.py` |
| `app/services.py`, `app/fonts/`, `dedupe.py`, `search.py`, `search_indexes.py` | `app/shared/*` |
| `app/models.py` | `app/models/{__init__,base,org_users,catalog_inventory,purchasing,sales_pos,finance_shifts,hr_payroll,system_audit}.py` |
| `app/schemas.py` | `app/schemas/{__init__,common,auth_users,catalog_inventory,sales_customers,purchasing_finance,hr,platform}.py` |
| `app/routers/core.py`, `app/routers/operations.py` | `app/api/{core,operations,router_registry}.py` |
| `app/routers/{auth_api,sessions_api,quick_switch,setup}.py` + `app/{sessions,session_hooks}.py` | `app/modules/auth/` |
| `app/routers/{medicines_api,clinical_api}.py` + `app/{gs1,clinical}.py` | `app/modules/catalog/` |
| `app/routers/{inventory_api,branches,shortages}.py` | `app/modules/inventory/` |
| `app/routers/{pos_sales_api,returns,shifts,daily_closing}.py` | `app/modules/pos/` |
| `app/routers/{suppliers_api,purchases_api}.py` | `app/modules/purchasing/` |
| `app/routers/customers_api.py` | `app/modules/customers/` |
| `app/routers/{finance_api,einvoice_api}.py` + `app/{accounting,einvoice}.py` | `app/modules/finance/` |
| `app/routers/{users,attendance,attendance_report,session_hours,leaves,advances,rota}.py` + `app/{session_hours,payslip}.py` | `app/modules/hr/` (`session_hours_router.py` in `api/`) |
| `app/routers/{dashboard_api,reports,report_extras,owner_kpi}.py` + `app/report_export.py` | `app/modules/analytics/` |
| `app/routers/{settings_api,notifications,audit,backup_api,system_status,data_export,diagnostics}.py` + `app/{settings_rules,alerts,backups,pg_restore_errors,system_status,data_export,integrity,go_live,safe_upgrade,seed}.py` | `app/modules/platform/` (`*_router.py` in `api/`) |
