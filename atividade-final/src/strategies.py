"""Estratégias intercambiáveis para calcular o cashback de uma despesa."""

from decimal import Decimal, ROUND_HALF_UP
from typing import Protocol


class DiscountStrategy(Protocol):
    """Contrato que todas as estratégias de benefício devem seguir."""

    def calculate(self, amount: Decimal) -> Decimal: ...


class NoDiscountStrategy:
    def calculate(self, amount: Decimal) -> Decimal:
        return Decimal("0.00")


class TieredCashbackStrategy:
    """Por compra: abaixo de R$ 100, 0%; a partir de R$ 100, 2%; de R$ 500, 5%."""

    def calculate(self, amount: Decimal) -> Decimal:
        if amount >= Decimal("500.00"):
            rate = Decimal("0.05")
        elif amount >= Decimal("100.00"):
            rate = Decimal("0.02")
        else:
            rate = Decimal("0.00")

        return (amount * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
