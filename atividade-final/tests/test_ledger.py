"""Limite, estorno/falhas e Strategy; cenários de borda identificados nos testes."""

from dataclasses import FrozenInstanceError
from datetime import date, datetime
from decimal import Decimal

import pytest

from src.ledger import AccountLedger, Entry
from src.strategies import NoDiscountStrategy, TieredCashbackStrategy


DAY = date(2026, 12, 11)


def test_default_and_custom_monthly_limits(repository):
    assert AccountLedger(repository).monthly_limit == Decimal("1000.00")
    assert AccountLedger(repository, monthly_limit="1500").monthly_limit == Decimal("1500.00")


def test_empty_ledger_has_zero_total(ledger):
    assert ledger.monthly_total(DAY) == Decimal("0.00")
    assert ledger.entries == ()


def test_exact_monthly_limit_is_allowed(ledger):
    ledger.add_entry(Entry("600", DAY))
    ledger.add_entry(Entry("400", DAY))
    assert ledger.monthly_total(DAY) == Decimal("1000.00")


def test_one_cent_over_limit_is_rejected_without_changes(ledger):
    # Borda 1: excesso de apenas um centavo sobre o limite.
    saved = ledger.add_entry(Entry("1000", DAY))
    with pytest.raises(ValueError, match="ultrapassa"):
        ledger.add_entry(Entry("0.01", DAY))
    assert ledger.entries == (saved,)
    assert ledger.monthly_total(DAY) == Decimal("1000.00")


def test_month_and_year_have_independent_limits(ledger):
    # Borda 2: virada de ano e mesmo mês em anos diferentes.
    months = [date(2026, 12, 31), date(2027, 1, 1), date(2027, 12, 1)]
    for month in months:
        ledger.add_entry(Entry("1000", month))
    for month in months:
        assert ledger.monthly_total(month) == Decimal("1000.00")


def test_decimal_addition_has_no_float_error(repository):
    ledger = AccountLedger(repository, monthly_limit="0.30")
    ledger.add_entry(Entry("0.10", DAY))
    ledger.add_entry(Entry("0.20", DAY))
    assert ledger.monthly_total(DAY) == Decimal("0.30")


@pytest.mark.parametrize("amount", ["0", "-0.01", "NaN", "Infinity", "abc", "1.001", 1.1, True, None])
def test_invalid_expense_amounts_are_rejected(amount):
    # Borda 3: não finitos, precisão excedente e tipos monetários inadequados.
    with pytest.raises(ValueError):
        Entry(amount, DAY)


@pytest.mark.parametrize("limit", ["0", "-1", "NaN", "0.001"])
def test_invalid_monthly_limits_are_rejected(repository, limit):
    with pytest.raises(ValueError):
        AccountLedger(repository, monthly_limit=limit)


@pytest.mark.parametrize("invalid_date", [None, "2026-12-11", datetime(2026, 12, 11)])
def test_invalid_dates_are_rejected(invalid_date):
    with pytest.raises(ValueError):
        Entry("100", invalid_date)


def test_no_discount_is_the_default_strategy(ledger):
    assert ledger.add_entry(Entry("500", DAY)).cashback == Decimal("0.00")


@pytest.mark.parametrize(("amount", "expected"), [
    ("99.99", "0.00"), ("100.00", "2.00"), ("100.01", "2.00"),
    ("499.99", "10.00"), ("500.00", "25.00"), ("500.01", "25.00"),
    ("500.10", "25.01"),
])
def test_tier_boundaries_and_cashback_rounding(ledger, amount, expected):
    # Borda 4: antes, no piso e depois das faixas; meio centavo arredonda para cima.
    ledger.set_strategy(TieredCashbackStrategy())
    saved = ledger.add_entry(Entry(amount, DAY))
    assert saved.cashback == Decimal(expected)
    assert ledger.entries == (saved,)


def test_cashback_does_not_release_gross_limit(ledger):
    # Borda 5: o benefício não autoriza uma despesa adicional acima do valor bruto.
    ledger.set_strategy(TieredCashbackStrategy())
    ledger.add_entry(Entry("1000", DAY))
    with pytest.raises(ValueError, match="ultrapassa"):
        ledger.add_entry(Entry("0.01", DAY))


def test_changing_strategy_preserves_previous_cashback(ledger):
    first = ledger.add_entry(Entry("100", DAY))
    ledger.set_strategy(TieredCashbackStrategy())
    second = ledger.add_entry(Entry("100", DAY))
    ledger.set_strategy(NoDiscountStrategy())
    third = ledger.add_entry(Entry("100", DAY))
    assert [entry.cashback for entry in ledger.entries] == [Decimal("0"), Decimal("2"), Decimal("0")]
    assert ledger.entries == (first, second, third)


def test_reversal_preserves_history_and_releases_original_month(ledger):
    original = ledger.add_entry(Entry("1000", date(2026, 12, 31)))
    january = ledger.add_entry(Entry("1000", date(2027, 1, 1)))
    reversed_entry = ledger.reverse(original.id)
    assert reversed_entry.is_reversed
    assert reversed_entry.id == original.id
    assert reversed_entry.amount == original.amount
    assert ledger.entries == (reversed_entry, january)
    assert ledger.monthly_total(date(2026, 12, 1)) == 0
    assert ledger.monthly_total(date(2027, 1, 1)) == Decimal("1000")
    ledger.add_entry(Entry("1000", date(2026, 12, 31)))


def test_reversal_after_strategy_change_keeps_cancelled_benefit(ledger):
    # Borda 6: estorno usa o benefício original, mesmo após trocar a Strategy.
    ledger.set_strategy(TieredCashbackStrategy())
    original = ledger.add_entry(Entry("500", DAY))
    ledger.set_strategy(NoDiscountStrategy())
    cancelled = ledger.reverse(original.id)
    assert cancelled.is_reversed
    assert cancelled.cashback == Decimal("25.00")  # Histórico do benefício cancelado.
    assert ledger.monthly_total(DAY) == 0


def test_duplicate_reversal_is_rejected(ledger):
    # Borda 7: uma segunda tentativa não libera limite duas vezes.
    original = ledger.add_entry(Entry("100", DAY))
    cancelled = ledger.reverse(original.id)
    with pytest.raises(ValueError, match="já foi estornada"):
        ledger.reverse(original.id)
    assert ledger.entries == (cancelled,)
    assert ledger.monthly_total(DAY) == 0


@pytest.mark.parametrize("entry_id", [0, -1, True, "1", None])
def test_invalid_reversal_ids_are_rejected(ledger, entry_id):
    with pytest.raises(ValueError, match="identificador"):
        ledger.reverse(entry_id)


def test_missing_expense_cannot_be_reversed(ledger):
    with pytest.raises(ValueError, match="não encontrada"):
        ledger.reverse(9223372036854775807)
    assert ledger.entries == ()


def test_failed_insert_rolls_back_and_allows_retry(ledger, repository, monkeypatch):
    # Borda 8: falha depois de escrever, não apenas antes de iniciar a operação.
    real_add = repository.add

    def fail_after_insert(entry):
        real_add(entry)
        raise RuntimeError("Falha após gravar")

    with monkeypatch.context() as patch:
        patch.setattr(repository, "add", fail_after_insert)
        with pytest.raises(RuntimeError, match="após gravar"):
            ledger.add_entry(Entry("1000", DAY))
    assert ledger.entries == ()
    assert ledger.monthly_total(DAY) == 0
    ledger.add_entry(Entry("1000", DAY))
    assert ledger.monthly_total(DAY) == Decimal("1000")


def test_failed_reversal_rolls_back_and_allows_retry(ledger, repository, monkeypatch):
    original = ledger.add_entry(Entry("1000", DAY))
    real_reverse = repository.mark_reversed

    def fail_after_update(entry_id):
        real_reverse(entry_id)
        raise RuntimeError("Falha após estornar")

    with monkeypatch.context() as patch:
        patch.setattr(repository, "mark_reversed", fail_after_update)
        with pytest.raises(RuntimeError, match="após estornar"):
            ledger.reverse(original.id)
    assert ledger.entries == (original,)
    assert ledger.monthly_total(DAY) == Decimal("1000")
    assert ledger.reverse(original.id).is_reversed
    assert ledger.monthly_total(DAY) == 0


def test_strategy_failure_does_not_write_expense(ledger):
    class BrokenStrategy:
        def calculate(self, amount):
            raise RuntimeError("Benefício indisponível")

    ledger.set_strategy(BrokenStrategy())
    with pytest.raises(RuntimeError, match="indisponível"):
        ledger.add_entry(Entry("100", DAY))
    assert ledger.entries == ()


@pytest.mark.parametrize("cashback", [Decimal("-1"), Decimal("101"), Decimal("NaN"), 0.0])
def test_invalid_strategy_result_does_not_write_expense(ledger, cashback):
    class InvalidStrategy:
        def calculate(self, amount):
            return cashback

    ledger.set_strategy(InvalidStrategy())
    with pytest.raises(ValueError):
        ledger.add_entry(Entry("100", DAY))
    assert ledger.entries == ()


def test_saved_entry_cannot_be_registered_again(ledger):
    original = ledger.add_entry(Entry("100", DAY))
    with pytest.raises(ValueError, match="nova despesa"):
        ledger.add_entry(original)
    assert ledger.entries == (original,)


def test_entry_is_immutable():
    entry = Entry("100", DAY)
    with pytest.raises(FrozenInstanceError):
        entry.amount = Decimal("0")
