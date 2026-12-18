"""Corrections of the categorisation by a person, and their evaluation (ROADMAP M20).

A person can correct the AI's category, subcategory and tone and the suggested
responsibility. The AI result stays unchanged in `Classification`; each correction is
stored in `ClassificationCorrection` and recorded in the immutable audit trail. The latest
correction per classification and field applies when the item is shown. Relevance is still
computed by code from the (corrected) category and tone, so a correction never lowers a
deadline or a dunning letter. A correction changes no status and triggers no action.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from sqlmodel import Session, col, select

from app.core.audit import write_human_audit_entry
from app.inbox.llm.schemas import TONES
from app.inbox.models import (
    Classification,
    ClassificationCorrection,
    CorrectionField,
    InboxItem,
)
from app.inbox.profiles import Profile
from app.inbox.responsibility import RESPONSIBLE_LABELS, parse_responsible

AUDIT_STEP = "correct_categorisation"

FIELD_LABELS: dict[CorrectionField, str] = {
    CorrectionField.CATEGORY: "Kategorie",
    CorrectionField.SUBCATEGORY: "Unterkategorie",
    CorrectionField.TONE: "Ton",
    CorrectionField.RESPONSIBLE: "Zuständigkeit",
}

TONE_LABELS: dict[str, str] = {
    "dringlich": "dringlich",
    "anliegen": "Anliegen (Antwort oder Handlung erbeten)",
    "info": "reine Mitteilung",
    "werbung": "werblich",
}

Corrections = dict[CorrectionField, ClassificationCorrection]


class CorrectionError(ValueError):
    """The correction is not possible or names a value the profile does not know."""


def latest_corrections(
    session: Session, classification_ids: Iterable[int]
) -> dict[int, Corrections]:
    """Current (not superseded) correction per field, by classification id."""
    ids = sorted(set(classification_ids))
    if not ids:
        return {}
    statement = (
        select(ClassificationCorrection)
        .where(col(ClassificationCorrection.classification_id).in_(ids))
        .where(col(ClassificationCorrection.superseded).is_(False))
        .order_by(col(ClassificationCorrection.id))
    )
    result: dict[int, Corrections] = {}
    for correction in session.exec(statement).all():
        if correction.classification_id is not None:
            result.setdefault(correction.classification_id, {})[correction.field] = correction
    return result


@dataclass(frozen=True)
class Categorisation:
    """Category, subcategory, tone and responsibility after corrections."""

    category: str | None
    subcategory: str | None
    tone: str | None
    # Corrected responsibility; None: the computed suggestion applies.
    responsible: str | None
    corrected: frozenset[CorrectionField] = field(default_factory=frozenset)


def effective(classification: Classification | None, corrections: Corrections) -> Categorisation:
    """AI values of the classification, overridden by the latest corrections."""
    values: dict[CorrectionField, str | None] = {
        CorrectionField.CATEGORY: classification.category if classification else None,
        CorrectionField.SUBCATEGORY: classification.subcategory if classification else None,
        CorrectionField.TONE: classification.tone if classification else None,
        CorrectionField.RESPONSIBLE: None,
    }
    for name, correction in corrections.items():
        values[name] = correction.corrected_value
    return Categorisation(
        category=values[CorrectionField.CATEGORY],
        subcategory=values[CorrectionField.SUBCATEGORY],
        tone=values[CorrectionField.TONE],
        responsible=values[CorrectionField.RESPONSIBLE],
        corrected=frozenset(corrections),
    )


def _validate(
    profile: Profile, category: str, subcategory: str | None, tone: str, responsible: str
) -> tuple[str, str | None, str, str]:
    spec = profile.category(category)
    if spec is None:
        raise CorrectionError("Unbekannte Kategorie.")
    if subcategory and subcategory not in {s.key for s in spec.subcategories}:
        raise CorrectionError("Die Unterkategorie gehört nicht zur gewählten Kategorie.")
    if tone not in TONES:
        raise CorrectionError("Unbekannter Ton.")
    parsed = parse_responsible(responsible)
    if parsed is None:
        raise CorrectionError("Zuständigkeit muss Inhaber oder Büro sein.")
    return category, subcategory or None, tone, parsed.value


def correct_categorisation(
    session: Session,
    item: InboxItem,
    profile: Profile,
    *,
    actor: str,
    category: str,
    subcategory: str | None,
    tone: str,
    responsible: str,
    suggested_responsible: str,
) -> list[ClassificationCorrection]:
    """Store a correction for every field that differs from what is shown now.

    `suggested_responsible` is the responsibility shown before the correction (computed or
    previously corrected). Each changed field gets its own audit entry (keys only).
    """
    if item.id is None or not profile.categories:
        raise CorrectionError("Für diesen Eingang ist keine Einstufung vorhanden.")
    classification = session.exec(
        select(Classification)
        .where(Classification.item_id == item.id)
        .order_by(col(Classification.id).desc())
    ).first()
    if classification is None or classification.id is None:
        raise CorrectionError("Der Eingang ist noch nicht eingestuft.")
    new_values = dict(
        zip(
            (
                CorrectionField.CATEGORY,
                CorrectionField.SUBCATEGORY,
                CorrectionField.TONE,
                CorrectionField.RESPONSIBLE,
            ),
            _validate(profile, category, subcategory, tone, responsible),
            strict=True,
        )
    )
    corrections = latest_corrections(session, [classification.id]).get(classification.id, {})
    current = effective(classification, corrections)
    shown: dict[CorrectionField, str | None] = {
        CorrectionField.CATEGORY: current.category,
        CorrectionField.SUBCATEGORY: current.subcategory,
        CorrectionField.TONE: current.tone,
        CorrectionField.RESPONSIBLE: current.responsible or suggested_responsible,
    }
    stored: list[ClassificationCorrection] = []
    for name, value in new_values.items():
        if shown[name] == value:
            continue
        previous = corrections.get(name)
        original = previous.suggested_value if previous else shown[name]
        if previous is not None:
            previous.superseded = True
            session.add(previous)
        write_human_audit_entry(
            session,
            item_id=item.id,
            step=AUDIT_STEP,
            actor=actor,
            details={"field": name.value, "from": shown[name], "to": value},
        )
        correction = ClassificationCorrection(
            item_id=item.id,
            classification_id=classification.id,
            field=name,
            suggested_value=original,
            corrected_value=value,
            suggested_category=classification.category,
            profile_key=profile.key,
        )
        session.add(correction)
        stored.append(correction)
    session.commit()
    return stored


def detach_corrections(session: Session, item_id: int) -> None:
    """On deletion or reprocessing of an item: keep its corrections (keys only) for the
    evaluation, but detach them so that they never apply to a new classification or to a
    new item with a reused id."""
    statement = select(ClassificationCorrection).where(ClassificationCorrection.item_id == item_id)
    for correction in session.exec(statement).all():
        correction.item_id = None
        correction.classification_id = None
        session.add(correction)


# --- evaluation ---


@dataclass(frozen=True)
class CorrectionPair:
    field: CorrectionField
    suggested: str | None
    corrected: str | None
    count: int


@dataclass
class CorrectionReport:
    """How often people corrected which suggestion, as a basis for profile improvements."""

    profile_key: str
    # Classifications of this profile still stored that carry an AI category.
    categorised: int
    corrected_items: int
    by_field: dict[CorrectionField, int]
    pairs: list[CorrectionPair]
    # AI category → (corrected, stored) for the correction rate per category.
    by_category: dict[str, tuple[int, int]]

    @property
    def correction_rate(self) -> float:
        return self.corrected_items / self.categorised if self.categorised else 0.0


# A pair that occurs this often is listed as a hint to improve the profile.
HINT_THRESHOLD = 2


def correction_report(session: Session, profile: Profile) -> CorrectionReport:
    """Compare the original suggestion with the current correction of each field.

    Superseded corrections do not count; a field set back to its suggestion does not count.
    """
    statement = (
        select(ClassificationCorrection)
        .where(ClassificationCorrection.profile_key == profile.key)
        .where(col(ClassificationCorrection.superseded).is_(False))
        .order_by(col(ClassificationCorrection.id))
    )
    pairs: Counter[tuple[CorrectionField, str | None, str | None]] = Counter()
    # Corrections made in one go share the classification (attached) or not (detached);
    # a detached correction counts as its own corrected item.
    groups: dict[tuple[str, int], str] = {}
    for correction in session.exec(statement).all():
        if correction.suggested_value == correction.corrected_value:
            continue
        pairs[(correction.field, correction.suggested_value, correction.corrected_value)] += 1
        group = (
            ("classification", correction.classification_id)
            if correction.classification_id is not None
            else ("correction", correction.id or 0)
        )
        groups.setdefault(group, correction.suggested_category or "")
    corrected_by_category = Counter(groups.values())
    stored = Counter(
        category
        for category in session.exec(
            select(Classification.category).where(col(Classification.category).is_not(None))
        ).all()
        if category in profile.category_keys
    )
    by_field = dict.fromkeys(CorrectionField, 0)
    for (name, _, _), count in pairs.items():
        by_field[name] += count
    return CorrectionReport(
        profile_key=profile.key,
        categorised=sum(stored.values()),
        corrected_items=len(groups),
        by_field=by_field,
        pairs=[
            CorrectionPair(name, suggested, corrected, count)
            for (name, suggested, corrected), count in sorted(
                pairs.items(), key=lambda entry: (-entry[1], entry[0][0], str(entry[0][1]))
            )
        ],
        by_category={
            key: (corrected_by_category.get(key, 0), stored.get(key, 0))
            for key in profile.category_keys
            if stored.get(key) or corrected_by_category.get(key)
        },
    )


def value_label(profile: Profile, name: CorrectionField, value: str | None) -> str:
    """German label of a stored key for the report."""
    if value is None:
        return "–"
    if name == CorrectionField.CATEGORY:
        spec = profile.category(value)
        return spec.label if spec else value
    if name == CorrectionField.SUBCATEGORY:
        for spec in profile.categories:
            for sub in spec.subcategories:
                if sub.key == value:
                    return f"{spec.label} · {sub.label}"
        return value
    if name == CorrectionField.TONE:
        return TONE_LABELS.get(value, value)
    parsed = parse_responsible(value)
    return RESPONSIBLE_LABELS[parsed] if parsed else value


def render_report_lines(report: CorrectionReport, profile: Profile) -> list[str]:
    """Plain-text summary for the command line."""
    lines = [
        f"Profil {report.profile_key}: {report.corrected_items} von {report.categorised} "
        f"eingestuften Eingängen korrigiert ({report.correction_rate:.0%}).",
    ]
    lines += [f"- {FIELD_LABELS[name]}: {count}" for name, count in report.by_field.items()]
    for pair in report.pairs:
        lines.append(
            f"  {FIELD_LABELS[pair.field]}: {value_label(profile, pair.field, pair.suggested)}"
            f" → {value_label(profile, pair.field, pair.corrected)} ({pair.count}×)"
        )
    return lines
