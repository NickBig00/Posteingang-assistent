"""Built-in rules. Every result carries a German reason shown to the reviewer."""

from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from pydantic import JsonValue

from app.inbox.models import RuleOutcome
from app.inbox.rules.amounts import amount_in_text
from app.inbox.rules.dates import (
    contract_term_ends,
    earliest_contract_end,
    notice_deadline,
    term_end,
)
from app.inbox.rules.engine import RuleCheck, RuleContext, rule

CENT = Decimal("0.01")


def _fmt(day: date) -> str:
    return day.strftime("%d.%m.%Y")


def _eur(amount: Decimal) -> str:
    return f"{amount:.2f} EUR"


@rule("required_fields")
def required_fields(context: RuleContext, params: Mapping[str, JsonValue]) -> RuleCheck:
    """All fields marked as required in the profile (or listed in `fields`) are present."""
    names = params.get("fields")
    specs = [
        spec
        for spec in context.doc_type.fields
        if (spec.name in names if isinstance(names, list) else spec.required)
    ]
    missing = [spec.name for spec in specs if context.fields.get(spec.name) is None]
    if missing:
        return RuleCheck(
            "required_fields",
            RuleOutcome.ERROR,
            f"Pflichtangaben fehlen: {', '.join(missing)}",
            {"missing": list(missing)},
        )
    return RuleCheck("required_fields", RuleOutcome.OK, "Alle Pflichtangaben vorhanden")


@rule("notice_period")
def notice_period(context: RuleContext, params: Mapping[str, JsonValue]) -> RuleCheck:
    """Notice period kept? Computes the earliest possible contract end from contract data."""
    name = "notice_period"
    member = context.member
    if member is None:
        return RuleCheck(
            name,
            RuleOutcome.WARNING,
            "Keine Vertragsdaten zur Mitgliedsnummer gefunden – Frist nicht prüfbar",
        )
    received = context.fields.get("eingangsdatum")
    if not isinstance(received, date):
        received = context.received_on
    if received < member.contract_start:
        return RuleCheck(
            name, RuleOutcome.WARNING, "Eingang liegt vor Vertragsbeginn – bitte prüfen"
        )

    earliest = earliest_contract_end(
        member.contract_start,
        member.minimum_term_months,
        member.renewal_period_months,
        member.notice_period_months,
        received,
    )
    data: dict[str, JsonValue] = {
        "vertragsende": earliest.isoformat(),
        "eingang": received.isoformat(),
        "frist_bis": notice_deadline(earliest, member.notice_period_months).isoformat(),
    }
    requested = context.fields.get("gewuenschtes_kuendigungsdatum")
    if not isinstance(requested, date):
        return RuleCheck(
            name, RuleOutcome.OK, f"Frühestmögliches Vertragsende: {_fmt(earliest)}", data
        )
    if requested < earliest:
        # Not in time: a human must decide (manual review); the earliest end is suggested.
        return RuleCheck(
            name,
            RuleOutcome.ERROR,
            f"Kündigungsfrist zum {_fmt(requested)} nicht eingehalten; "
            f"frühestmögliches Vertragsende: {_fmt(earliest)}",
            data,
        )
    ends = contract_term_ends(
        member.contract_start, member.minimum_term_months, member.renewal_period_months, requested
    )
    if requested not in ends:
        effective = next(end for end in ends if end >= requested)
        data["vertragsende"] = effective.isoformat()
        return RuleCheck(
            name,
            RuleOutcome.WARNING,
            f"{_fmt(requested)} ist kein Laufzeitende; der Vertrag endet zum {_fmt(effective)}",
            data,
        )
    data["vertragsende"] = requested.isoformat()
    return RuleCheck(
        name, RuleOutcome.OK, f"Frist eingehalten; Vertragsende zum {_fmt(requested)}", data
    )


@rule("pause_period")
def pause_period(context: RuleContext, params: Mapping[str, JsonValue]) -> RuleCheck:
    """Pause period complete, in order, not in the past and not longer than `max_months`."""
    name = "pause_period"
    start, end = context.fields.get("zeitraum_von"), context.fields.get("zeitraum_bis")
    if not isinstance(start, date) or not isinstance(end, date):
        return RuleCheck(name, RuleOutcome.WARNING, "Zeitraum unvollständig – nicht prüfbar")
    if end < start:
        return RuleCheck(name, RuleOutcome.ERROR, "Ende der Pause liegt vor dem Beginn")
    max_months = params.get("max_months")
    if isinstance(max_months, int):
        latest_end = term_end(start, max_months)
        if end > latest_end:
            return RuleCheck(
                name,
                RuleOutcome.ERROR,
                f"Pause überschreitet die Maximaldauer von {max_months} Monaten "
                f"(höchstens bis {_fmt(latest_end)})",
                {"max_bis": latest_end.isoformat()},
            )
    received = context.fields.get("eingangsdatum")
    received = received if isinstance(received, date) else context.received_on
    if start < received:
        return RuleCheck(
            name,
            RuleOutcome.WARNING,
            f"Beginn {_fmt(start)} liegt vor dem Eingang {_fmt(received)}",
        )
    days = (end - start).days + 1
    return RuleCheck(
        name,
        RuleOutcome.OK,
        f"Zeitraum {_fmt(start)} bis {_fmt(end)} gültig ({days} Tage)",
        {"tage": days},
    )


# Invoice fields (ROADMAP M21): the AI extracts them, code does all the arithmetic.
_INVOICE_AMOUNT_FIELDS = ("betrag", "netto", "umsatzsteuer")
HUNDRED = Decimal(100)


def _decimal(value: object) -> Decimal | None:
    return value if isinstance(value, Decimal) else None


def _positions(value: object) -> list[Decimal]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, Decimal)]


def _rate(value: Decimal) -> str:
    return f"{value.normalize():f}".replace(".", ",") + " %"


def _missing_in_text(context: RuleContext) -> list[str]:
    """Extracted amounts (and the tax rate) that do not occur in the document text."""
    missing = []
    for name in (*_INVOICE_AMOUNT_FIELDS, "steuersatz"):
        value = _decimal(context.fields.get(name))
        if value is not None and not amount_in_text(value, context.text):
            shown = _rate(value) if name == "steuersatz" else _eur(value)
            missing.append(f"{name} ({shown})")
    for index, position in enumerate(_positions(context.fields.get("positionen")), start=1):
        if not amount_in_text(position, context.text):
            missing.append(f"positionen[{index}] ({_eur(position)})")
    return missing


@rule("invoice_totals")
def invoice_totals(context: RuleContext, params: Mapping[str, JsonValue]) -> RuleCheck:
    """Positions add up to net, net + VAT = gross (`betrag`), VAT matches an allowed rate.

    Works only on the extracted fields `betrag`, `netto`, `umsatzsteuer`, `steuersatz`
    (percent) and `positionen`. Before any arithmetic, every extracted amount must occur in
    the document text (deterministic cross-check); otherwise the result is "not verifiable".
    `vat_rates` lists the allowed tax rates in percent.
    """
    name = "invoice_totals"
    amount = _decimal(context.fields.get("betrag"))
    if amount is None:
        return RuleCheck(name, RuleOutcome.WARNING, "Kein Betrag extrahiert – nicht prüfbar")
    if amount <= 0:
        return RuleCheck(name, RuleOutcome.ERROR, f"Betrag {_eur(amount)} ist nicht positiv")

    missing = _missing_in_text(context)
    if missing:
        return RuleCheck(
            name,
            RuleOutcome.WARNING,
            f"Nicht im Dokumenttext gefunden: {', '.join(missing)} – nicht prüfbar",
            {"nicht_im_text": [entry.split(" ")[0] for entry in missing]},
        )
    net = _decimal(context.fields.get("netto"))
    vat = _decimal(context.fields.get("umsatzsteuer"))
    if net is None or vat is None:
        absent = [n for n, v in (("netto", net), ("umsatzsteuer", vat)) if v is None]
        return RuleCheck(
            name,
            RuleOutcome.WARNING,
            f"Nicht extrahiert: {', '.join(absent)} – Summen nicht prüfbar",
        )

    problems = []
    positions = _positions(context.fields.get("positionen"))
    if positions and sum(positions, Decimal(0)) != net:
        problems.append(
            f"Positionen ergeben {_eur(sum(positions, Decimal(0)))}, Netto ist {_eur(net)}"
        )
    if (net + vat - amount).copy_abs() > CENT:
        problems.append(f"Netto + Steuer ({_eur(net + vat)}) ≠ Betrag ({_eur(amount)})")
    raw_rates = params.get("vat_rates")
    rates = [Decimal(str(r)) for r in raw_rates] if isinstance(raw_rates, list) else []
    rate = _decimal(context.fields.get("steuersatz"))
    if rate is not None:
        if rates and rate not in rates:
            problems.append(f"Steuersatz {_rate(rate)} ist nicht zulässig")
        elif (net * rate / HUNDRED - vat).copy_abs() > CENT:
            problems.append(f"Steuer {_eur(vat)} passt nicht zum Steuersatz {_rate(rate)}")
    elif rates and not any((net * r / HUNDRED - vat).copy_abs() <= CENT for r in rates):
        # Without an extracted rate the invoice may mix several rates: a human checks it.
        if problems:
            problems.append(f"Steuer {_eur(vat)} passt zu keinem zulässigen Steuersatz")
        else:
            return RuleCheck(
                name,
                RuleOutcome.WARNING,
                f"Steuer {_eur(vat)} passt zu keinem einzelnen zulässigen Steuersatz "
                "(mehrere Sätze?) – bitte prüfen",
            )
    if problems:
        return RuleCheck(name, RuleOutcome.ERROR, "; ".join(problems))
    return RuleCheck(name, RuleOutcome.OK, f"Summen plausibel (Betrag {_eur(amount)})")
