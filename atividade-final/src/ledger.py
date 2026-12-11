"""Modelo e regras de negócio, separados da persistência."""

from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Protocol

from .strategies import DiscountStrategy, NoDiscountStrategy


def _validate_amount(value: Decimal | str | int, *, allow_zero: bool = False) -> Decimal:
    """Converte valores para Decimal e rejeita valores monetários inválidos."""
    if isinstance(value, (float, bool)):
        raise ValueError("Use texto, inteiro ou Decimal para informar valores")

    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount < 0 or (amount == 0 and not allow_zero):
            raise ValueError("O valor deve ser finito e positivo; só cashback permite zero")
        rounded = amount.quantize(Decimal("0.01"))
        if amount != rounded:
            raise ValueError("O valor deve ter no máximo duas casas decimais")
        return rounded
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("Valor monetário inválido") from exc


@dataclass(frozen=True)
class Entry:
    """Uma despesa com valor e data, imutável após a criação."""

    amount: Decimal | str | int
    occurred_on: date
    cashback: Decimal = Decimal("0.00")
    id: int | None = None
    is_reversed: bool = False

    def __post_init__(self) -> None:
        # frozen=True exige esta forma de normalizar o valor na inicialização.
        object.__setattr__(self, "amount", _validate_amount(self.amount))
        object.__setattr__(self, "cashback", _validate_amount(self.cashback, allow_zero=True))
        if self.cashback > self.amount:
            raise ValueError("Cashback não pode exceder o valor da despesa")
        if type(self.occurred_on) is not date:
            raise ValueError("Informe uma data válida, sem horário")
        if self.id is not None and (type(self.id) is not int or self.id <= 0):
            raise ValueError("O identificador deve ser um inteiro positivo")
        if type(self.is_reversed) is not bool:
            raise ValueError("O estado de estorno deve ser booleano")


class LedgerRepository(Protocol):
    """Contrato de persistência usado pelo domínio, sem dependência de SQL."""

    def transaction(self) -> AbstractContextManager[None]: ...
    def add(self, entry: Entry) -> Entry: ...
    def get(self, entry_id: int) -> Entry | None: ...
    def mark_reversed(self, entry_id: int) -> None: ...
    def list_entries(self) -> tuple[Entry, ...]: ...
    def monthly_total(self, month: date) -> Decimal: ...


class AccountLedger:
    """Guarda despesas e impede que o total bruto ultrapasse o limite mensal."""

    def __init__(
        self,
        repository: LedgerRepository,
        monthly_limit: Decimal | str | int = "1000.00",
        strategy: DiscountStrategy | None = None,
    ) -> None:
        self._monthly_limit = _validate_amount(monthly_limit)
        self._repository = repository
        self._strategy = strategy if strategy is not None else NoDiscountStrategy()

    def set_strategy(self, strategy: DiscountStrategy) -> None:
        """Troca a estratégia para as próximas despesas, preservando as anteriores."""
        self._strategy = strategy

    @property
    def monthly_limit(self) -> Decimal:
        return self._monthly_limit

    @property
    def entries(self) -> tuple[Entry, ...]:
        with self._repository.transaction():
            return self._repository.list_entries()

    def monthly_total(self, month: date) -> Decimal:
        """Soma as despesas não estornadas do mês e ano da data informada."""
        if type(month) is not date:
            raise ValueError("Informe uma data válida, sem horário")
        with self._repository.transaction():
            return self._repository.monthly_total(month)

    def add_entry(self, entry: Entry) -> Entry:
        """Valida o limite bruto e retorna a despesa registrada com seu cashback."""
        if not isinstance(entry, Entry):
            raise ValueError("Informe uma instância de Entry")
        if entry.id is not None or entry.is_reversed:
            raise ValueError("Informe uma nova despesa, sem identificador ou estorno")
        # A leitura do consumo e a escrita precisam ocorrer na mesma transação.
        with self._repository.transaction():
            total = self._repository.monthly_total(entry.occurred_on)
            if total + entry.amount > self.monthly_limit:
                raise ValueError("A despesa ultrapassa o limite mensal")
            registered_entry = replace(entry, cashback=self._strategy.calculate(entry.amount))
            registered_entry = self._repository.add(registered_entry)
        return registered_entry

    def reverse(self, entry_id: int) -> Entry:
        """Estorna integralmente, preservando o registro e liberando o mês original.

        O cashback gravado permanece como histórico do benefício cancelado.
        Não se recalcula o cashback com a estratégia atual.
        """
        if type(entry_id) is not int or entry_id <= 0:
            raise ValueError("O identificador deve ser um inteiro positivo")
        with self._repository.transaction():
            original = self._repository.get(entry_id)
            if original is None:
                raise ValueError("Despesa não encontrada")
            if original.is_reversed:
                raise ValueError("A despesa já foi estornada")
            self._repository.mark_reversed(entry_id)
        return replace(original, is_reversed=True)
