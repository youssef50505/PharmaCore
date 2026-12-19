"""The search indexes must never stop an install.

pg_trgm is optional: a PostgreSQL installed without postgresql-contrib, or a role that may not create extensions
(the usual arrangement on a managed provider), has to finish `alembic upgrade head` and open the app. A clean
database on such a server used to abort the baseline revision with a RuntimeError, so the operator's first command
failed. These tests drive both refusals through a fake connection, so the fallback is proven without needing a
PostgreSQL that lacks contrib.
"""
import pytest
from sqlalchemy.exc import ProgrammingError

from app.shared import search_indexes


class _Result:
    def __init__(self, value):
        self._value = value

    def scalar(self):
        return self._value


class _Savepoint:
    def __init__(self, connection):
        self._connection = connection

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class FakeConnection:
    """Answers the availability probe and records every statement, refusing CREATE EXTENSION when asked to."""

    def __init__(self, available=True, may_create_extension=True):
        self.available = available
        self.may_create_extension = may_create_extension
        self.statements = []

    def execute(self, statement):
        return _Result(self.available)

    def begin_nested(self):
        return _Savepoint(self)

    def exec_driver_sql(self, statement):
        self.statements.append(statement)
        if statement.startswith("CREATE EXTENSION") and not self.may_create_extension:
            raise ProgrammingError(statement, {}, Exception('permission denied to create extension "pg_trgm"'))
        return None


def _joined(connection):
    return "\n".join(connection.statements)


def test_a_server_without_pg_trgm_gets_plain_indexes_instead_of_an_abort():
    connection = FakeConnection(available=False)

    search_indexes.create_all(connection)
    search_indexes.create_fold_all(connection)

    joined = _joined(connection)
    assert "CREATE INDEX IF NOT EXISTS ix_medicines_name_en_search ON medicines (name_en)" in joined
    assert "CREATE INDEX IF NOT EXISTS ix_customers_phone_search ON customers (phone)" in joined
    assert "ix_medicines_name_ar_fold_search" in joined
    assert "gin_trgm_ops" not in joined
    assert not [s for s in connection.statements if s.startswith("CREATE EXTENSION")]


def test_a_role_that_may_not_create_the_extension_still_installs():
    connection = FakeConnection(available=True, may_create_extension=False)

    search_indexes.create_all(connection)
    search_indexes.create_fold_all(connection)

    joined = _joined(connection)
    assert "gin_trgm_ops" not in joined
    assert "CREATE INDEX IF NOT EXISTS ix_medicines_barcode_search ON medicines (barcode)" in joined


def test_a_server_with_pg_trgm_gets_the_trigram_indexes_and_drops_the_plain_ones():
    connection = FakeConnection(available=True, may_create_extension=True)

    search_indexes.create_all(connection)

    joined = _joined(connection)
    assert "CREATE INDEX IF NOT EXISTS ix_medicines_name_en_trgm ON medicines USING gin (name_en gin_trgm_ops)" in joined
    assert "DROP INDEX IF EXISTS ix_medicines_name_en_search" in joined
    # the plain index is dropped before the trigram one is built, so a server that gains contrib converges
    assert joined.index("DROP INDEX IF EXISTS ix_medicines_name_en_search") < joined.index("ix_medicines_name_en_trgm")


def test_downgrade_drops_whichever_variant_was_built():
    joined = "\n".join(search_indexes.drop_statements() + search_indexes.drop_fold_statements())

    assert "DROP INDEX IF EXISTS ix_medicines_name_en_trgm" in joined
    assert "DROP INDEX IF EXISTS ix_medicines_name_en_search" in joined
    assert "DROP INDEX IF EXISTS ix_medicines_name_ar_fold_trgm" in joined
    assert "DROP INDEX IF EXISTS ix_medicines_name_ar_fold_search" in joined


@pytest.mark.parametrize("available", [True, False])
def test_the_fold_expression_index_always_covers_the_same_expression(available):
    connection = FakeConnection(available=available)

    search_indexes.create_fold_all(connection)

    built = [s for s in connection.statements if s.startswith("CREATE INDEX") and "fold" in s]
    assert built, connection.statements
    for statement in built:
        assert "replace(" in statement
