from collections.abc import Mapping
from datetime import date
from decimal import Decimal

import pytest
from pydantic import JsonValue
from sqlmodel import Session

from app.core.members import Member
from app.core.profiles import PROFILES_DIR
from app.inbox.models import RuleOutcome
from app.inbox.profiles import DocumentType, Profile, load_profile
from app.inbox.rules import RULES, RuleContext, run_rules, validate_profile_rules
from app.inbox.rules.builtin import invoice_totals, notice_period, pause_period, required_fields
from app.inbox.rules.engine import (
    FieldValue,
    RuleCheck,
    UnknownRuleError,
    find_member,
    rule,
    typed_fields,
)
from app.inbox.seed import seed_members

RECEIVED = date(2026, 10, 15)


@pytest.fixture(scope="module")
def profile() -> Profile:
    return load_profile(PROFILES_DIR / "fitness.yaml")


def _member(**overrides: object) -> Member:
    values: dict[str, object] = {
        "member_number": "M-99999",
        "name": "Fiktiv Mitglied",
        "email": "fiktiv@example.com",
        "contract_start": date(2024, 3, 1),
        "minimum_term_months": 12,
        "notice_period_months": 1,
        "renewal_period_months": 1,
        "monthly_fee_eur": Decimal("29.90"),
    } | overrides
    return Member(**values)


def _ctx(
    doc_type: DocumentType,
    fields: Mapping[str, FieldValue],
    member: Member | None = None,
    text: str = "",
) -> RuleContext:
    complete = {spec.name: None for spec in doc_type.fields} | dict(fields)
    return RuleContext(doc_type, complete, text, RECEIVED, member)


# --- profile / engine ---


def test_all_profile_rules_are_implemented(profile: Profile) -> None:
    validate_profile_rules(profile)
    assert {"required_fields", "notice_period", "pause_period", "invoice_totals"} <= set(RULES)


def test_unknown_rule_in_profile_is_rejected(profile: Profile) -> None:
    data = profile.model_dump()
    data["document_types"][0]["rules"].append({"rule": "gibt_es_nicht", "params": {}})
    broken = Profile.model_validate(data)

    with pytest.raises(UnknownRuleError, match="gibt_es_nicht"):
        validate_profile_rules(broken)


def test_crashing_rule_becomes_error_result(profile: Profile) -> None:
    @rule("test_crash")
    def crash(context: RuleContext, params: Mapping[str, JsonValue]) -> None:
        raise RuntimeError("bug")

    data = profile.document_type("sonstiges").model_dump()
    data["rules"] = [{"rule": "test_crash", "params": {}}]
    doc_type = DocumentType.model_validate(data)
    try:
        checks = run_rules(_ctx(doc_type, {}))
    finally:
        del RULES["test_crash"]

    assert checks[0].outcome == RuleOutcome.ERROR
    assert "RuntimeError" in checks[0].reason


def test_typed_fields_converts_json(profile: Profile) -> None:
    fields = typed_fields(
        profile.document_type("rechnung"),
        {"rechnungsdatum": "2026-09-10", "betrag": "499.80", "e_rechnung": False, "lieferant": ""},
    )

    assert fields["rechnungsdatum"] == date(2026, 9, 10)
    assert fields["betrag"] == Decimal("499.80")
    assert fields["e_rechnung"] is False
    assert fields["lieferant"] is None
    assert fields["rechnungsnummer"] is None


def test_find_member(session: Session) -> None:
    seed_members(session)

    assert find_member(session, "M-10004") is not None
    assert find_member(session, "M-00000") is None
    assert find_member(session, None) is None


# --- required_fields ---


def test_required_fields_ok(profile: Profile) -> None:
    doc_type = profile.document_type("probetraining_anfrage")

    check = required_fields(_ctx(doc_type, {"name": "A", "kontakt": "a@example.com"}), {})

    assert check.outcome == RuleOutcome.OK


def test_required_fields_missing(profile: Profile) -> None:
    doc_type = profile.document_type("rechnung")

    check = required_fields(_ctx(doc_type, {"lieferant": "X", "betrag": Decimal("1.00")}), {})

    assert check.outcome == RuleOutcome.ERROR
    assert check.data["missing"] == ["rechnungsnummer", "rechnungsdatum", "e_rechnung"]


def test_required_fields_false_boolean_counts_as_present(profile: Profile) -> None:
    doc_type = profile.document_type("rechnung")
    fields = {
        "lieferant": "X",
        "rechnungsnummer": "1",
        "rechnungsdatum": date(2026, 1, 1),
        "betrag": Decimal("1.00"),
        "e_rechnung": False,
    }

    assert required_fields(_ctx(doc_type, fields), {}).outcome == RuleOutcome.OK


def test_required_fields_explicit_list(profile: Profile) -> None:
    doc_type = profile.document_type("probetraining_anfrage")

    check = required_fields(_ctx(doc_type, {"name": "A"}), {"fields": ["kontakt"]})

    assert check.outcome == RuleOutcome.ERROR
    assert "kontakt" in check.reason


# --- notice_period ---


def _kuendigung(profile: Profile, received: date | None, requested: date | None) -> RuleContext:
    return _ctx(
        profile.document_type("kuendigung"),
        {"eingangsdatum": received, "gewuenschtes_kuendigungsdatum": requested},
        _member(),
    )


def test_notice_without_member_is_warning(profile: Profile) -> None:
    ctx = _ctx(profile.document_type("kuendigung"), {"eingangsdatum": RECEIVED})

    check = notice_period(ctx, {})

    assert check.outcome == RuleOutcome.WARNING
    assert "nicht prüfbar" in check.reason


def test_notice_kept_exactly_on_deadline(profile: Profile) -> None:
    check = notice_period(_kuendigung(profile, date(2026, 9, 30), date(2026, 10, 31)), {})

    assert check.outcome == RuleOutcome.OK
    assert check.data["vertragsende"] == "2026-10-31"
    assert check.data["frist_bis"] == "2026-09-30"


def test_notice_one_day_late(profile: Profile) -> None:
    check = notice_period(_kuendigung(profile, date(2026, 10, 1), date(2026, 10, 31)), {})

    assert check.outcome == RuleOutcome.ERROR  # missed notice period → manual review
    assert "nicht eingehalten" in check.reason
    assert check.data["vertragsende"] == "2026-11-30"


def test_notice_next_possible_date(profile: Profile) -> None:
    check = notice_period(_kuendigung(profile, date(2026, 9, 14), None), {})

    assert check.outcome == RuleOutcome.OK
    assert check.data["vertragsende"] == "2026-10-31"
    assert "31.10.2026" in check.reason


def test_notice_requested_date_is_not_a_term_end(profile: Profile) -> None:
    check = notice_period(_kuendigung(profile, date(2026, 9, 1), date(2026, 11, 15)), {})

    assert check.outcome == RuleOutcome.WARNING
    assert check.data["vertragsende"] == "2026-11-30"


def test_notice_during_minimum_term(profile: Profile) -> None:
    check = notice_period(_kuendigung(profile, date(2024, 6, 1), date(2024, 12, 31)), {})

    assert check.outcome == RuleOutcome.ERROR
    assert check.data["vertragsende"] == "2025-02-28"


def test_notice_leap_year_term_end(profile: Profile) -> None:
    ctx = _ctx(
        profile.document_type("kuendigung"),
        {"eingangsdatum": date(2028, 1, 31), "gewuenschtes_kuendigungsdatum": date(2028, 2, 29)},
        _member(contract_start=date(2027, 3, 1)),
    )

    check = notice_period(ctx, {})

    assert check.outcome == RuleOutcome.OK
    assert check.data["vertragsende"] == "2028-02-29"


def test_notice_missing_receipt_date_falls_back_to_received_on(profile: Profile) -> None:
    check = notice_period(_kuendigung(profile, None, None), {})

    assert check.data["eingang"] == RECEIVED.isoformat()
    assert check.data["vertragsende"] == "2026-11-30"


def test_notice_received_before_contract_start(profile: Profile) -> None:
    check = notice_period(_kuendigung(profile, date(2024, 1, 1), None), {})

    assert check.outcome == RuleOutcome.WARNING
    assert "vor Vertragsbeginn" in check.reason


# --- pause_period ---


def _pause(profile: Profile, start: date | None, end: date | None) -> RuleContext:
    return _ctx(
        profile.document_type("vertragspause"),
        {"zeitraum_von": start, "zeitraum_bis": end, "eingangsdatum": None},
    )


def test_pause_ok(profile: Profile) -> None:
    check = pause_period(_pause(profile, date(2026, 11, 1), date(2027, 1, 31)), {"max_months": 6})

    assert check.outcome == RuleOutcome.OK
    assert check.data["tage"] == 92


def test_pause_exactly_max_duration(profile: Profile) -> None:
    check = pause_period(_pause(profile, date(2026, 11, 1), date(2027, 4, 30)), {"max_months": 6})

    assert check.outcome == RuleOutcome.OK


def test_pause_one_day_too_long(profile: Profile) -> None:
    check = pause_period(_pause(profile, date(2026, 11, 1), date(2027, 5, 1)), {"max_months": 6})

    assert check.outcome == RuleOutcome.ERROR
    assert check.data["max_bis"] == "2027-04-30"


def test_pause_max_duration_over_leap_february(profile: Profile) -> None:
    ctx = _pause(profile, date(2027, 12, 31), date(2028, 2, 29))

    assert pause_period(ctx, {"max_months": 2}).outcome == RuleOutcome.OK
    ctx = _pause(profile, date(2027, 12, 31), date(2028, 3, 1))
    assert pause_period(ctx, {"max_months": 2}).outcome == RuleOutcome.ERROR


def test_pause_end_before_start(profile: Profile) -> None:
    check = pause_period(_pause(profile, date(2026, 12, 31), date(2026, 12, 1)), {})

    assert check.outcome == RuleOutcome.ERROR


def test_pause_single_day(profile: Profile) -> None:
    check = pause_period(_pause(profile, date(2026, 12, 1), date(2026, 12, 1)), {})

    assert check.outcome == RuleOutcome.OK
    assert check.data["tage"] == 1


def test_pause_incomplete(profile: Profile) -> None:
    assert pause_period(_pause(profile, date(2026, 12, 1), None), {}).outcome == RuleOutcome.WARNING


def test_pause_starting_in_the_past(profile: Profile) -> None:
    check = pause_period(_pause(profile, date(2026, 10, 1), date(2026, 10, 31)), {})

    assert check.outcome == RuleOutcome.WARNING
    assert "vor dem Eingang" in check.reason


# --- invoice_totals (ROADMAP M21: extracted fields plus cross-check in the text) ---


def _invoice_params(profile: Profile) -> Mapping[str, JsonValue]:
    return next(
        r for r in profile.document_type("rechnung").rules if r.rule == "invoice_totals"
    ).params


def _invoice_text(positions: list[str], net: str, vat: str, gross: str) -> str:
    lines = ["Rechnungsnummer: R-1", *(f"Position {i}: {p} EUR" for i, p in enumerate(positions))]
    lines += [
        f"Nettobetrag: {net} EUR",
        f"Umsatzsteuer 19 %: {vat} EUR",
        f"Gesamtbetrag: {gross} EUR",
    ]
    return "\n".join(lines)


def _invoice(
    profile: Profile,
    text: str,
    amount: str | None,
    net: str | None = None,
    vat: str | None = None,
    rate: str | None = None,
    positions: list[str] | None = None,
) -> RuleContext:
    def dec(value: str | None) -> Decimal | None:
        return Decimal(value) if value is not None else None

    fields: dict[str, FieldValue] = {
        "betrag": dec(amount),
        "netto": dec(net),
        "umsatzsteuer": dec(vat),
        "steuersatz": dec(rate),
        "positionen": [Decimal(p) for p in positions] if positions else None,
    }
    return _ctx(profile.document_type("rechnung"), fields, text=text)


def _check(context: RuleContext, profile: Profile) -> RuleCheck:
    return invoice_totals(context, _invoice_params(profile))


def test_invoice_profile_has_no_patterns_any_more(profile: Profile) -> None:
    params = _invoice_params(profile)

    assert not [key for key in params if key.endswith("_patterns")]
    assert {"netto", "umsatzsteuer", "steuersatz", "positionen"} <= {
        spec.name for spec in profile.document_type("rechnung").fields
    }


def test_invoice_plausible(profile: Profile) -> None:
    text = _invoice_text(["300.00", "120.00"], "420.00", "79.80", "499.80")
    context = _invoice(profile, text, "499.80", "420.00", "79.80", "19", ["300.00", "120.00"])

    check = _check(context, profile)

    assert check.outcome == RuleOutcome.OK
    assert "499.80 EUR" in check.reason


def test_invoice_positions_do_not_add_up(profile: Profile) -> None:
    text = _invoice_text(["200.00", "100.00"], "350.00", "66.50", "416.50")
    context = _invoice(profile, text, "416.50", "350.00", "66.50", "19", ["200.00", "100.00"])

    check = _check(context, profile)

    assert check.outcome == RuleOutcome.ERROR
    assert "Positionen ergeben 300.00 EUR" in check.reason


def test_invoice_net_plus_vat_not_gross(profile: Profile) -> None:
    text = _invoice_text([], "100.00", "19.00", "120.00")

    check = _check(_invoice(profile, text, "120.00", "100.00", "19.00"), profile)

    assert check.outcome == RuleOutcome.ERROR
    assert "≠ Betrag" in check.reason


def test_invoice_reduced_vat_rate_accepted(profile: Profile) -> None:
    text = "Netto 100,00 EUR, USt 7 %: 7,00 EUR, Summe 107,00 EUR"

    check = _check(_invoice(profile, text, "107.00", "100.00", "7.00", "7.00"), profile)

    assert check.outcome == RuleOutcome.OK


def test_invoice_rate_not_allowed(profile: Profile) -> None:
    text = "Netto 100,00 EUR, USt 10 %: 10,00 EUR, Summe 110,00 EUR"

    check = _check(_invoice(profile, text, "110.00", "100.00", "10.00", "10"), profile)

    assert check.outcome == RuleOutcome.ERROR
    assert "Steuersatz 10 % ist nicht zulässig" in check.reason


def test_invoice_vat_does_not_match_extracted_rate(profile: Profile) -> None:
    text = "Netto 100,00 EUR, USt 19 %: 7,00 EUR, Summe 107,00 EUR"

    check = _check(_invoice(profile, text, "107.00", "100.00", "7.00", "19"), profile)

    assert check.outcome == RuleOutcome.ERROR
    assert "passt nicht zum Steuersatz 19 %" in check.reason


def test_invoice_without_rate_and_unknown_vat_needs_a_human(profile: Profile) -> None:
    # Possibly several tax rates on one invoice: not an error, but a warning.
    text = "Netto 200,00 EUR, Umsatzsteuer 26,00 EUR, Summe 226,00 EUR"

    check = _check(_invoice(profile, text, "226.00", "200.00", "26.00"), profile)

    assert check.outcome == RuleOutcome.WARNING
    assert "keinem einzelnen zulässigen Steuersatz" in check.reason


def test_invoice_without_rate_but_matching_vat_is_ok(profile: Profile) -> None:
    text = _invoice_text([], "100.00", "19.00", "119.00")

    check = _check(_invoice(profile, text, "119.00", "100.00", "19.00"), profile)

    assert check.outcome == RuleOutcome.OK


def test_invoice_rounding_tolerance_one_cent(profile: Profile) -> None:
    text = _invoice_text([], "33.33", "6.33", "39.66")  # 33.33 * 0.19 = 6.3327

    check = _check(_invoice(profile, text, "39.66", "33.33", "6.33", "19"), profile)

    assert check.outcome == RuleOutcome.OK


def test_invoice_xrechnung(profile: Profile) -> None:
    text = (
        "<cac:TaxSubtotal><cbc:Percent>19</cbc:Percent></cac:TaxSubtotal>"
        '<cbc:TaxAmount currencyID="EUR">47.50</cbc:TaxAmount>'
        '<cbc:LineExtensionAmount currencyID="EUR">250.00</cbc:LineExtensionAmount>'
        '<cbc:TaxExclusiveAmount currencyID="EUR">250.00</cbc:TaxExclusiveAmount>'
        '<cbc:PayableAmount currencyID="EUR">297.50</cbc:PayableAmount>'
    )
    context = _invoice(profile, text, "297.50", "250.00", "47.50", "19.00", ["250.00"])

    check = _check(context, profile)

    assert check.outcome == RuleOutcome.OK


def test_invoice_pdf_with_labels_separated_from_amounts(profile: Profile) -> None:
    # Real PDFs often yield the labels in one block and the amounts in another (finding
    # behind decision 7.3): the old patterns found nothing, the extracted fields still work.
    text = "\n".join(
        [
            "Pos. Bezeichnung Menge Einzelpreis Gesamt",
            "1 Wartung Heizung 2 181,00 362,00",
            "2 Dichtungssatz 1 1.000,00 1.000,00",
            "Nettobetrag",
            "Umsatzsteuer 19 %",
            "Rechnungsbetrag",
            "1.362,00 €",
            "258,78 €",
            "1.620,78 €",
        ]
    )
    context = _invoice(profile, text, "1620.78", "1362.00", "258.78", "19", ["362.00", "1000.00"])

    check = _check(context, profile)

    assert check.outcome == RuleOutcome.OK


@pytest.mark.parametrize(
    ("override", "named"),
    [
        ({"amount": "1234.56"}, "betrag (1234.56 EUR)"),
        ({"net": "1234.56"}, "netto (1234.56 EUR)"),
        ({"vat": "1234.56"}, "umsatzsteuer (1234.56 EUR)"),
        ({"rate": "7"}, "steuersatz (7 %)"),
        ({"positions": ["300.00", "999.00"]}, "positionen[2] (999.00 EUR)"),
    ],
)
def test_invoice_amount_missing_in_text_is_not_verifiable(
    profile: Profile, override: dict[str, object], named: str
) -> None:
    text = _invoice_text(["300.00", "120.00"], "420.00", "79.80", "499.80")
    values: dict[str, object] = {
        "amount": "499.80",
        "net": "420.00",
        "vat": "79.80",
        "rate": "19",
        "positions": ["300.00", "120.00"],
    } | override

    check = _check(_invoice(profile, text, **values), profile)  # type: ignore[arg-type]

    assert check.outcome == RuleOutcome.WARNING
    assert "nicht prüfbar" in check.reason
    assert named in check.reason


def test_invoice_missing_amount_wins_over_wrong_sums(profile: Profile) -> None:
    # A value the AI may have invented must not trigger a reply to the supplier.
    text = _invoice_text([], "100.00", "19.00", "119.00")

    check = _check(_invoice(profile, text, "119.00", "100.00", "25.00"), profile)

    assert check.outcome == RuleOutcome.WARNING
    assert check.data == {"nicht_im_text": ["umsatzsteuer"]}


@pytest.mark.parametrize(
    ("amount", "expected"),
    [(None, RuleOutcome.WARNING), ("0.00", RuleOutcome.ERROR)],
)
def test_invoice_missing_or_zero_amount(
    profile: Profile, amount: str | None, expected: RuleOutcome
) -> None:
    check = _check(_invoice(profile, "Gesamtbetrag: 0.00 EUR", amount), profile)

    assert check.outcome == expected


def test_invoice_without_net_or_vat_is_not_verifiable(profile: Profile) -> None:
    check = _check(_invoice(profile, "Gesamtbetrag: 10,00 EUR", "10.00"), profile)

    assert check.outcome == RuleOutcome.WARNING
    assert "netto, umsatzsteuer" in check.reason
    assert "nicht prüfbar" in check.reason


def test_invoice_positions_round_trip_through_typed_fields(profile: Profile) -> None:
    doc_type = profile.document_type("rechnung")

    typed = typed_fields(doc_type, {"positionen": ["300.00", "120.00"], "betrag": "420.00"})
    empty = typed_fields(doc_type, {"positionen": []})

    assert typed["positionen"] == [Decimal("300.00"), Decimal("120.00")]
    assert empty["positionen"] is None
