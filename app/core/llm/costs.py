"""Cost estimate of text LLM calls (pilot metrics, ROADMAP_pilot P7).

Providers bill by tokens; the audit trail does not keep token counts. The estimate therefore
uses a flat amount per call, `LLM_COST_PER_CALL_EUR` (default 0.01 EUR, an assumption that the
operator compares with the provider's invoice). Calls of the offline `fake` provider cost
nothing.
"""

import os

COST_VARIABLE = "LLM_COST_PER_CALL_EUR"
DEFAULT_COST_PER_CALL_EUR = 0.01
FREE_PROVIDERS = frozenset({"fake"})


def llm_cost_per_call_eur() -> float:
    """Estimated cost of one text LLM call in EUR (invalid or negative values: the default)."""
    raw = (os.environ.get(COST_VARIABLE) or "").strip()
    if not raw:
        return DEFAULT_COST_PER_CALL_EUR
    try:
        value = float(raw.replace(",", "."))
    except ValueError:
        return DEFAULT_COST_PER_CALL_EUR
    return value if value >= 0 else DEFAULT_COST_PER_CALL_EUR
