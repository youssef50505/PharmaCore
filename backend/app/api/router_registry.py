"""Single place that lists every router mounted by app.main (order is the OpenAPI order)."""
from fastapi import Depends, FastAPI

from app.core.errors import AUTH_ERROR_RESPONSES
from app.core.security import branch_scope
from app.api import core
from app.api import operations
from app.modules.analytics.api import owner_kpi
from app.modules.analytics.api import report_extras
from app.modules.finance.api import ledger_api
from app.modules.hr.api import payroll_run as payroll_run_api
from app.modules.analytics.api import reports
from app.modules.auth.api import quick_switch
from app.modules.auth.api import sessions_api
from app.modules.auth.api import setup
from app.modules.catalog.api import catalog_import_api
from app.modules.contacts.api import contacts_import_api
from app.modules.catalog.api import clinical_api
from app.modules.catalog.api import controlled_api
from app.modules.catalog.api import vat_treatment_api
from app.modules.inventory.api import transit_api
from app.modules.eptts.api import eptts_api
from app.modules.finance.api import einvoice_api
from app.modules.finance.api import finance_api
from app.modules.hr.api import advances
from app.modules.hr.api import attendance
from app.modules.hr.api import attendance_report
from app.modules.hr.api import leaves
from app.modules.hr.api import rota
from app.modules.hr.api import session_hours_router as session_hours
from app.modules.hr.api import users
from app.modules.inventory.api import branches
from app.modules.inventory.api import shortages
from app.modules.platform.api import audit
from app.modules.platform.api import backup_api
from app.modules.platform.api import data_export_router
from app.modules.platform.api import license_api
from app.modules.platform.api import notifications
from app.modules.platform.api import settings_api
from app.modules.platform.api import system_status_router
from app.modules.pos.api import daily_closing
from app.modules.pos.api import insurance_api
from app.modules.pos.api import returns
from app.modules.pos.api import shifts

# (router, scoped_by_branch, documents_auth_errors)
ROUTERS = [
    (core.router, True, False),
    (operations.router, True, False),
    (finance_api.router, True, True),
    (users.router, True, True),
    (attendance.router, True, True),
    (reports.router, True, True),
    (notifications.router, True, True),
    (branches.router, True, True),
    (audit.router, True, True),
    (backup_api.router, True, True),
    (settings_api.router, True, True),
    (system_status_router.router, True, True),
    (data_export_router.router, True, True),
    (license_api.router, False, True),
    (returns.router, True, True),
    (shifts.router, True, True),
    (daily_closing.router, True, True),
    (report_extras.router, True, True),
    (ledger_api.router, True, True),
    (payroll_run_api.router, True, True),
    (attendance_report.router, True, True),
    (sessions_api.router, True, True),
    (leaves.router, True, True),
    (advances.router, True, True),
    (rota.router, True, True),
    (quick_switch.router, True, True),
    (session_hours.router, True, True),
    (owner_kpi.router, True, True),
    (clinical_api.router, True, True),
    (catalog_import_api.router, True, True),
    (contacts_import_api.router, True, True),
    (controlled_api.router, True, True),
    (vat_treatment_api.router, True, True),
    (transit_api.router, True, True),
    (shortages.router, True, True),
    (einvoice_api.router, True, True),
    (eptts_api.router, True, True),
    (insurance_api.router, True, True),
    (setup.router, False, False),
]


def register_routers(app: FastAPI) -> None:
    for router, scoped, auth_errors in ROUTERS:
        kwargs = {}
        if scoped:
            kwargs["dependencies"] = [Depends(branch_scope)]
        if auth_errors:
            kwargs["responses"] = AUTH_ERROR_RESPONSES
        app.include_router(router, **kwargs)
