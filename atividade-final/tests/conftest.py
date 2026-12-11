"""O mesmo conjunto de regras pode ser verificado em memória e no PostgreSQL."""

from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
import os
from uuid import uuid4

import pytest

from src.ledger import AccountLedger


class MemoryRepository:
    """Dublê usado somente nos testes, com rollback de seus registros."""

    def __init__(self):
        self._entries = {}
        self._next_id = 1

    @contextmanager
    def transaction(self):
        snapshot = self._entries.copy()
        try:
            yield
        except Exception:
            self._entries = snapshot
            raise

    def add(self, entry):
        saved = replace(entry, id=self._next_id)
        self._next_id += 1
        self._entries[saved.id] = saved
        return saved

    def get(self, entry_id):
        return self._entries.get(entry_id)

    def mark_reversed(self, entry_id):
        self._entries[entry_id] = replace(self._entries[entry_id], is_reversed=True)

    def list_entries(self):
        return tuple(self._entries.values())

    def monthly_total(self, month):
        return sum(
            (entry.amount for entry in self._entries.values()
             if not entry.is_reversed
             and (entry.occurred_on.year, entry.occurred_on.month) == (month.year, month.month)),
            Decimal("0.00"),
        )


BACKENDS = ["memory"]
if os.environ.get("TEST_DATABASE_URL"):
    BACKENDS.append(pytest.param("postgres", marks=pytest.mark.integration))


@pytest.fixture(params=BACKENDS)
def repository(request):
    if request.param == "memory":
        yield MemoryRepository()
        return

    import psycopg
    from src.repository import PostgresLedgerRepository

    dsn = os.environ["TEST_DATABASE_URL"]
    account_id = f"pytest-{uuid4()}"
    repository = PostgresLedgerRepository(dsn, account_id)
    try:
        repository.initialize_schema()
        yield repository
    finally:
        repository.close()
        # Remove somente a conta exclusiva deste teste, sem limpar dados do usuário.
        with psycopg.connect(dsn) as connection:
            connection.execute("DELETE FROM ledger_entries WHERE account_id = %s", (account_id,))


@pytest.fixture
def ledger(repository):
    return AccountLedger(repository)
