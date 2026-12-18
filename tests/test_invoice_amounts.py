"""Cross-check of extracted amounts against the document text (ROADMAP M21)."""

from decimal import Decimal

import pytest

from app.inbox.rules.amounts import amount_in_text, amount_spellings


@pytest.mark.parametrize(
    "text",
    [
        "Summe: 362,00 EUR",
        "Summe: 362.00 EUR",
        "Summe: 362 EUR",
        "Summe: 362,- €",
        "Summe: 362,0 €",
        "Summe 362,00€",
        "Summe EUR 362.00",
        "Summe:362,00",
        '<cbc:PayableAmount currencyID="EUR">362.00</cbc:PayableAmount>',
        "1 Wartung 2 181,00 362,00",
    ],
)
def test_amount_found_in_spelling_variants(text: str) -> None:
    assert amount_in_text(Decimal("362.00"), text)


@pytest.mark.parametrize(
    "text",
    [
        "Gesamt: 1.362,00 EUR",
        "Gesamt: 1362,00 EUR",
        "Gesamt: 1362.00 EUR",
        "Gesamt: 1,362.00 EUR",
        "Gesamt: 1 362,00 EUR",
        "Gesamt: 1\u202f362,00 EUR",
        "Gesamt: 1\u00a0362,00 EUR",
        "Gesamt: 1'362.00 CHF-Schreibweise",
        "Gesamt: 1362 €",
        "Gesamt: 1.362 €",
    ],
)
def test_thousands_separator_variants(text: str) -> None:
    assert amount_in_text(Decimal("1362.00"), text)


@pytest.mark.parametrize(
    "text",
    [
        "Gesamt: 1.362,00 EUR",  # 362,00 is only part of a larger amount
        "Gesamt: 1362,00 EUR",
        "Gesamt: 362,50 EUR",  # different cents
        "Gesamt: 3620,00 EUR",
        "Gesamt: 0,362 EUR",
        "nur Text ohne Betrag",
        "",
    ],
)
def test_amount_not_found_inside_other_numbers(text: str) -> None:
    assert not amount_in_text(Decimal("362.00"), text)


def test_cents_are_never_dropped_when_not_zero() -> None:
    assert amount_in_text(Decimal("79.80"), "USt 79,8 EUR")
    assert not amount_in_text(Decimal("79.85"), "USt 79,8 EUR")
    assert not amount_in_text(Decimal("79.85"), "USt 79 EUR")


def test_negative_amounts_match_by_absolute_value() -> None:
    assert amount_in_text(Decimal("-20.00"), "Rabatt: -20,00 EUR")


def test_spellings_for_small_amount() -> None:
    assert {"7,00", "7.00", "7", "7,0", "7.0"} <= amount_spellings(Decimal("7"))
