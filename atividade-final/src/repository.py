"""Repository PostgreSQL: consultas, gravações e transações por conta."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import date
from decimal import Decimal
import os
from typing import Iterator

import psycopg

from .ledger import Entry


class PostgresLedgerRepository:
    def __init__(self, database_url: str, account_id: str = "default") -> None:
        if not account_id.strip():
            raise ValueError("Informe um identificador para a conta")
        self._account_id = account_id
        self._connection = psycopg.connect(database_url, autocommit=True)

    @classmethod
    def from_env(cls, account_id: str = "default") -> "PostgresLedgerRepository":
        database_url = os.environ.get("DATABASE_URL")
        if not database_url:
            raise ValueError("Configure DATABASE_URL para um banco PostgreSQL")
        return cls(database_url, account_id)

    def initialize_schema(self) -> None:
        """Cria a tabela e o índice, preservando os registros já existentes."""
        with self._connection.transaction():
            self._connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                ("motor-descontos:schema",),
            )
            self._connection.execute("""
                CREATE TABLE IF NOT EXISTS ledger_entries (
                    id BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    account_id TEXT NOT NULL,
                    amount NUMERIC NOT NULL
                        CHECK (amount > 0 AND amount = round(amount, 2)
                               AND amount NOT IN ('NaN'::numeric, 'Infinity'::numeric)),
                    occurred_on DATE NOT NULL,
                    cashback NUMERIC NOT NULL
                        CHECK (cashback >= 0 AND cashback <= amount
                               AND cashback = round(cashback, 2))
                )
            """)
            self._connection.execute("""
                ALTER TABLE ledger_entries
                ADD COLUMN IF NOT EXISTS is_reversed BOOLEAN NOT NULL DEFAULT FALSE
            """)
            self._connection.execute("""
                CREATE INDEX IF NOT EXISTS ledger_entries_account_date
                ON ledger_entries (account_id, occurred_on)
            """)

    @contextmanager
    def transaction(self) -> Iterator[None]:
        # O bloqueio por conta impede duas despesas concorrentes de usarem o
        # mesmo saldo. Libera automaticamente no commit ou rollback.
        with self._connection.transaction():
            self._connection.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
            self._connection.execute(
                "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
                (f"motor-descontos:account:{self._account_id}",),
            )
            yield

    def add(self, entry: Entry) -> Entry:
        row = self._connection.execute(
            """INSERT INTO ledger_entries (account_id, amount, occurred_on, cashback)
               VALUES (%s, %s, %s, %s) RETURNING id""",
            (self._account_id, entry.amount, entry.occurred_on, entry.cashback),
        ).fetchone()
        return replace(entry, id=row[0])

    def get(self, entry_id: int) -> Entry | None:
        row = self._connection.execute(
            """SELECT amount, occurred_on, cashback, id, is_reversed
               FROM ledger_entries WHERE account_id = %s AND id = %s""",
            (self._account_id, entry_id),
        ).fetchone()
        return Entry(*row) if row else None

    def mark_reversed(self, entry_id: int) -> None:
        self._connection.execute(
            """UPDATE ledger_entries SET is_reversed = TRUE
               WHERE account_id = %s AND id = %s""",
            (self._account_id, entry_id),
        )

    def list_entries(self) -> tuple[Entry, ...]:
        rows = self._connection.execute(
            """SELECT amount, occurred_on, cashback, id, is_reversed FROM ledger_entries
               WHERE account_id = %s ORDER BY id""",
            (self._account_id,),
        ).fetchall()
        return tuple(Entry(*row) for row in rows)

    def monthly_total(self, month: date) -> Decimal:
        row = self._connection.execute(
            """SELECT COALESCE(SUM(amount), 0) FROM ledger_entries
               WHERE account_id = %s AND NOT is_reversed
                 AND occurred_on >= date_trunc('month', %s::date)
                 AND occurred_on < date_trunc('month', %s::date) + INTERVAL '1 month'""",
            (self._account_id, month, month),
        ).fetchone()
        return row[0]

    def close(self) -> None:
        self._connection.close()
