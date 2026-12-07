"""Profit and loss, VAT and product movement reports: the queries and figures behind the routes.

The work moved into three modules, one per report family (report_extras_pnl, report_extras_vat,
report_extras_movement), with the month window and the owner check they share in report_extras_core.
This module keeps every name importable where the routes and the tests have always found it.

Both profit and loss and the movement report are read only: they never write and never touch the medicines data.
Money is Decimal; floats appear only in the output. Profit and loss follows the same accrual view as the finance
page: revenue of completed sales, minus the cost of goods sold when they were sold, minus operating expenses of
the month (supplier payments are not deducted twice)."""
from app.modules.analytics.report_extras_core import (  # noqa: F401  moved out; the names stay importable from here
    EXPENSE_AR, EXPENSE_EN, _month_bounds, _owner,
)
from app.modules.analytics.report_extras_movement import (  # noqa: F401  moved out; the names stay importable from here
    _apply_returns, _last_sale_dates, _movement_name, _sold_in_window, _stock_on_hand, product_movement,
)
from app.modules.analytics.report_extras_pnl import (  # noqa: F401  moved out; the names stay importable from here
    _pnl_numbers, profit_loss, profit_loss_export,
)
from app.modules.analytics.report_extras_vat import vat_report  # noqa: F401  moved out; the names stay importable from here
