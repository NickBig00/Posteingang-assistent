"""Deterministic pre-filter for health data before every AI call (ROADMAP M17).

Mails that refer to health (illness, injuries, doctors, therapy, pregnancy, ...) must not
reach the LLM. The pipeline runs this check first; on a hit the item goes to manual review
with the suggestion to move it to the physio mailbox, which a person has to approve.

The term list is tuned for recall: a false alarm only costs manual work, a miss sends
health data to the AI. Matched terms are never stored or logged, because they would
reveal the health information themselves.
"""

import re
import time
from dataclasses import dataclass

from sqlmodel import Session, select

from app.core.audit import write_audit_entry
from app.inbox.models import Suggestion

# Bump when the patterns change, so the audit trail shows which list was applied.
HEALTH_FILTER_VERSION = "health_filter_v1"
# Audit step and `model` value: a deterministic rule, not an AI model.
HEALTH_FILTER_STEP = "health_filter"
RULE_ACTOR_MODEL = "regel"
# Suggested action on a hit; stored as a suggestion that is *not* AI-generated.
PHYSIO_ACTION = "ins_physio_postfach_verschieben"
PHYSIO_ACTION_LABEL = "Ins Physio-Postfach verschieben"
HOLD_REASON = "Gesundheitsbezug erkannt – nicht an die KI gegeben"

# Word stems, lower case. `\b` marks a word start where the stem also occurs inside
# harmless words (e.g. "Rezeption", "Kooperation", "abgebrochen", "Geburtstag").
_PATTERNS: tuple[str, ...] = (
    # illness, sick leave, health insurance
    r"krank",
    r"arbeitsunf[äa]hig",
    r"\bau-bescheinigung",
    r"gesundheit",
    r"\bpatient",
    r"\bsymptom",
    r"\bimpf",
    # doctors, findings, prescriptions
    r"(?<!schw)[äa]rzt",  # not "Schwarztee"
    r"aerzt",
    r"\battest",
    r"diagnos",
    r"\bbefund",
    r"\brezept(e|es|en)?\b",
    r"heilmittel",
    r"medikament",
    r"\btablette",
    r"medizin(?!b[äa]ll)",  # not "Medizinball" (gym equipment)
    r"\bklinik",
    r"\bheilpraktiker",
    # therapy and rehabilitation
    r"therap",
    r"physio",
    r"\breha\b",
    r"\breha-",
    r"rehabilit",
    r"\bkur\b",
    r"\bkuraufenthalt",
    r"\boperation",
    r"\boperiert",
    r"\bop-termin",
    # injuries and pain
    r"verletz",
    r"\bunfall",
    r"schmerz",
    r"bandscheib",
    r"kreuzband",
    r"meniskus",
    r"fraktur",
    r"\bzerrung",
    r"\bprellung",
    r"\bgebrochen",
    r"knochenbruch",
    r"beinbruch",
    r"armbruch",
    r"entz[üu]nd",
    r"muskelfaserriss",
    r"b[äa]nderriss",
    # pregnancy
    r"schwanger",
    r"mutterschutz",
    r"entbindung",
    # disability and care
    r"behinder",
    r"pflegegrad",
    r"pflegebed[üu]rftig",
    # chronic and serious illness
    r"diabet",
    r"asthma",
    r"blutdruck",
    r"herzinfarkt",
    r"herzerkrank",
    r"herzrhythmus",
    r"herzinsuff",
    r"\bkrebs",
    r"\bchemo",
    r"schlaganfall",
    r"epilep",
    r"\barthros",
    r"rheuma",
    r"osteopor",
    r"allergi",
    r"migr[äa]ne",
    # mental health
    r"depress",
    r"psych",
    r"burn-?out",
    r"angstst[öo]rung",
    r"panikattack",
    # infections
    r"corona",
    r"covid",
    r"grippe",
    r"(?<!des)infekt",  # not "Desinfektion"
    r"quarant[äa]ne",
    # English
    r"\bhealth",
    r"\bmedical",
    r"\bsick",
    r"\binjur",
    r"\bdoctor",
    r"\bpregnan",
    r"\billness",
    r"\bsurgery",
)
_HEALTH_RE = re.compile("|".join(f"(?:{p})" for p in _PATTERNS), re.IGNORECASE)

# Addresses and links are removed before the check: the customer's own domain or a
# sender's address may contain "physio" without the mail being about health.
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)


def _without_addresses(text: str) -> str:
    return _URL_RE.sub(" ", _EMAIL_RE.sub(" ", text))


def mentions_health(*texts: str | None) -> bool:
    """True if any of the texts refers to health. Deterministic, no AI involved."""
    return any(text and _HEALTH_RE.search(_without_addresses(text)) for text in texts)


@dataclass(frozen=True)
class HealthCheck:
    """Result of one pre-filter run. Holds no matched terms on purpose (data minimisation)."""

    hit: bool


def screen(session: Session, item_id: int, *texts: str | None) -> HealthCheck:
    """Run the pre-filter and record it in the audit trail without any content.

    The audit entry holds only the filter version and the result; its input hash is
    computed from the step and item id, not from the mail text.
    """
    started = time.perf_counter()
    hit = mentions_health(*texts)
    write_audit_entry(
        session,
        item_id=item_id,
        step=HEALTH_FILTER_STEP,
        model=RULE_ACTOR_MODEL,
        model_params={
            "filter_version": HEALTH_FILTER_VERSION,
            "result": "treffer" if hit else "kein_treffer",
        },
        input_text=f"{HEALTH_FILTER_STEP}:{item_id}",
        duration_ms=int((time.perf_counter() - started) * 1000),
    )
    return HealthCheck(hit=hit)


def physio_suggestion(item_id: int) -> Suggestion:
    """The suggestion stored on a hit: a rule result, therefore not marked as AI."""
    return Suggestion(
        item_id=item_id, action=PHYSIO_ACTION, draft_text=None, is_ai_suggestion=False
    )


def is_health_hold(suggestion: Suggestion | None) -> bool:
    """True if the item was stopped by the pre-filter (the suggestion is the rule's)."""
    return (
        suggestion is not None
        and suggestion.action == PHYSIO_ACTION
        and not suggestion.is_ai_suggestion
    )


def item_is_health_hold(session: Session, item_id: int) -> bool:
    statement = (
        select(Suggestion).where(Suggestion.item_id == item_id).order_by(Suggestion.id.desc())  # type: ignore[union-attr]
    )
    return is_health_hold(session.exec(statement).first())
