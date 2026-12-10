"""Primeira etapa: despesas e controle do limite mensal em memória."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation


def _validate_amount(value: Decimal | str | int) -> Decimal:
    """Converte valores para Decimal e rejeita valores monetários inválidos."""
    if isinstance(value, (float, bool)):
        raise ValueError("Use texto, inteiro ou Decimal para informar valores")

    try:
        amount = Decimal(value)
        if not amount.is_finite() or amount <= 0:
            raise ValueError("O valor deve ser positivo e finito")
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

    def __post_init__(self) -> None:
        # frozen=True exige esta forma de normalizar o valor na inicialização.
        object.__setattr__(self, "amount", _validate_amount(self.amount))
        if type(self.occurred_on) is not date:
            raise ValueError("Informe uma data válida, sem horário")


class AccountLedger:
    """Guarda despesas e impede que o total bruto ultrapasse o limite mensal."""

    def __init__(self, monthly_limit: Decimal | str | int = "1000.00") -> None:
        self._monthly_limit = _validate_amount(monthly_limit)
        self._entries: list[Entry] = []

    @property
    def monthly_limit(self) -> Decimal:
        return self._monthly_limit

    @property
    def entries(self) -> tuple[Entry, ...]:
        # Uma tupla impede que a lista interna seja alterada fora de add_entry.
        return tuple(self._entries)

    def monthly_total(self, month: date) -> Decimal:
        """Soma as despesas do mesmo mês e ano da data informada."""
        if type(month) is not date:
            raise ValueError("Informe uma data válida, sem horário")
        return sum(
            (
                entry.amount
                for entry in self._entries
                if entry.occurred_on.year == month.year
                and entry.occurred_on.month == month.month
            ),
            Decimal("0.00"),
        )

    def add_entry(self, entry: Entry) -> None:
        """Registra a despesa; se exceder o limite, rejeita sem alterar o saldo."""
        if not isinstance(entry, Entry):
            raise ValueError("Informe uma instância de Entry")
        if self.monthly_total(entry.occurred_on) + entry.amount > self.monthly_limit:
            raise ValueError("A despesa ultrapassa o limite mensal")
        self._entries.append(entry)
