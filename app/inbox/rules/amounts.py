"""Deterministic cross-check: does an extracted amount appear in the document text?

The AI extracts invoice amounts as fields (ROADMAP M21). Before the totals are checked,
every extracted amount must be found in the text that was read from the document, in one
of its usual spellings (`1.362,00`, `1362,00`, `1362.00`, `1,362.00`, `1 362,00`, `1362`,
with or without `€`/`EUR`). An amount that cannot be found makes the check "not
verifiable": the AI may have misread or invented it.
"""

import re
from decimal import Decimal

# Thousands separator and decimal separator; both separators must differ.
_SEPARATORS: tuple[tuple[str, str], ...] = (
    ("", ","),
    ("", "."),
    (".", ","),
    (" ", ","),
    ("'", ","),
    (",", "."),
    (" ", "."),
    ("'", "."),
)
# Whitespace variants that PDFs use as thousands separator.
_SPACES = re.compile(r"[\u00a0\u2009\u202f]")
# No digit (or a digit group joined by `.`, `,` or `'`) directly before or after the
# amount, so `362,00` does not match inside `1.362,00` and `362` not inside `362,50`. A
# plain space before the amount is allowed: table columns in PDF text are separated by
# spaces (`2 181,00 362,00`).
_BEFORE = r"(?<![\d])(?<![\d][.,'])"
_AFTER = r"(?![\d])(?![.,]\d)"


def _group(digits: str, separator: str) -> str:
    if not separator:
        return digits
    head = len(digits) % 3 or 3
    parts = [digits[:head]] + [digits[i : i + 3] for i in range(head, len(digits), 3)]
    return separator.join(parts)


def amount_spellings(amount: Decimal) -> set[str]:
    """All accepted spellings of `amount` (sign ignored), without currency."""
    value = abs(amount).quantize(Decimal("0.01"))
    whole, cents = f"{value:.2f}".split(".")
    spellings: set[str] = set()
    for thousands, decimal_mark in _SEPARATORS:
        integer = _group(whole, thousands)
        spellings.add(f"{integer}{decimal_mark}{cents}")
        if cents.endswith("0"):
            spellings.add(f"{integer}{decimal_mark}{cents[0]}")
        if cents == "00":
            spellings.add(integer)
    return spellings


def amount_in_text(amount: Decimal, text: str) -> bool:
    """True if `amount` occurs in `text` in one of its accepted spellings."""
    haystack = _SPACES.sub(" ", text)
    return any(
        re.search(_BEFORE + re.escape(spelling) + _AFTER, haystack)
        for spelling in sorted(amount_spellings(amount), key=len, reverse=True)
    )
