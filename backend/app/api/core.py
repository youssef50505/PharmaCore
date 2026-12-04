"""Router aggregator for authentication, dashboard, catalog and sales (kept so the registry order, and with it the
OpenAPI path order, stays stable). Import symbols from their real modules, not from here."""
from fastapi import APIRouter

from app.modules.analytics.api import dashboard_api
from app.modules.auth.api import auth_api
from app.modules.catalog.api import medicines_api
from app.modules.pos.api import delivery
from app.modules.pos.api import held, pos_sales_api

router = APIRouter()
router.include_router(auth_api.router)
router.include_router(dashboard_api.router)
router.include_router(medicines_api.router)
router.include_router(pos_sales_api.router)
router.include_router(held.router)
router.include_router(delivery.router)
