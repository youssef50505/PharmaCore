"""Router aggregator for inventory, suppliers, purchases and customers (see app/api/core.py). Import symbols from
their real modules, not from here."""
from fastapi import APIRouter

from app.modules.customers.api import customers_api
from app.modules.inventory.api import count_api, inventory_api, recall_api
from app.modules.purchasing.api import purchases_api, supplier_prices_api, suppliers_api

router = APIRouter()
router.include_router(inventory_api.router)
router.include_router(recall_api.router)
router.include_router(count_api.router)
router.include_router(suppliers_api.router)
router.include_router(supplier_prices_api.router)
router.include_router(purchases_api.router)
router.include_router(customers_api.router)
