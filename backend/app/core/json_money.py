"""JSON responses that carry money as a number with its exact text.

Money columns are read as `Decimal` (`app.models.base`). A `Decimal` is not JSON serialisable, and
casting it to `float` in the encoder would put the drift back exactly where this change removed it:
the arithmetic would be exact and the answer would still leave as a double. So the encoder writes the
`Decimal`'s own text as a JSON number, and the client's parser is what turns it into a number. Money on
screen needs two decimals, and a JSON number is the wire format the frontend already reads.

Everything that is not a container or a `Decimal` goes through `json.dumps` unchanged, so a type the
encoder cannot render still raises instead of being quietly stringified.
"""
import json

from decimal import Decimal
from fastapi.responses import JSONResponse


def dump_exact(value) -> str:
    """`json.dumps`, except a `Decimal` becomes a JSON number written from its own digits."""
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"a non-finite money value cannot be sent as JSON: {value!r}")
        return format(value, "f")
    if isinstance(value, dict):
        return "{" + ",".join(
            json.dumps(str(k), ensure_ascii=False) + ":" + dump_exact(v) for k, v in value.items()
        ) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(dump_exact(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False)


class ExactJSONResponse(JSONResponse):
    """The app's default response: a `Decimal` leaves as a JSON number with its exact text."""

    def render(self, content) -> bytes:
        return dump_exact(content).encode("utf-8")
