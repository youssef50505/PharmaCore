"""Central pagination configuration for PharmaCore.

These values define the maximum data a single API request may return.
They are the single source of truth for all list endpoints.
"""

# ---------------------------------------------------------------------------
# Global pagination limits
# ---------------------------------------------------------------------------
# The default number of rows returned when a request does not specify a limit.
# Small enough to keep responses fast on 1 vCPU; large enough to cover most
# screens without requiring a second request.
DEFAULT_LIMIT = 100

# Hard upper bound on total rows a single request may return.
# Set by the `le` constraint on every list endpoint's `limit` query param.
MAX_LIMIT = 1000

# Maximum days a report or history window may span without explicit owner approval.
# (Applied in the report layer, not the API layer.)
DEFAULT_WINDOW_DAYS = 30
MAX_WINDOW_DAYS = 2 * 365  # 2 years

# Maximum number of rows a single SQL query may join in memory before pagination is enforced.
# Used by services that aggregate parent + child rows (e.g. customer list totals).
MAX_AGGREGATE_BATCH = 500
