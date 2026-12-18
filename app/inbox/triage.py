"""Rows of the inbox list and the daily overview: category, relevance, responsibility.

Shared by the list (`/inbox`) and the daily overview (`/inbox/tagesuebersicht`), so that
every figure of the overview is computed exactly like the list it links to (ROADMAP M20).
Nothing here changes, deletes or moves an item.
"""

from dataclasses import dataclass, replace
from datetime import date

from sqlmodel import Session, col, select

from app.inbox.corrections import Corrections, effective, latest_corrections
from app.inbox.models import Classification, CorrectionField, InboxItem, ItemStatus, RuleResult
from app.inbox.profiles import CategorySpec, Profile
from app.inbox.relevance import (
    RELEVANCE_ORDER,
    Assessment,
    Relevance,
    assess,
    in_advertising_view,
    is_dunning,
    local_date,
)
from app.inbox.responsibility import (
    Responsibility,
    Responsible,
    parse_responsible,
    suggest_responsible,
)
from app.inbox.review import traffic_light

# Mailbox filter value for items without a mailbox (uploads, sample data).
NO_MAILBOX = "ohne"


@dataclass(frozen=True)
class InboxRow:
    """One line of the inbox list with its category (AI or corrected), relevance (computed)
    and suggested responsibility."""

    item: InboxItem
    classification: Classification | None
    light: str | None
    category: CategorySpec | None
    subcategory: str | None
    subcategory_label: str | None
    tone: str | None
    assessment: Assessment | None
    advertising: bool
    # None for finished items (rejected, done), like the relevance.
    responsibility: Responsibility | None
    corrected: frozenset[CorrectionField] = frozenset()

    @property
    def category_corrected(self) -> bool:
        return bool({CorrectionField.CATEGORY, CorrectionField.SUBCATEGORY} & self.corrected)


def inbox_row(
    item: InboxItem,
    classification: Classification | None,
    light: str | None,
    profile: Profile,
    today: date,
    corrections: Corrections | None = None,
) -> InboxRow:
    values = effective(classification, corrections or {})
    category = profile.category(values.category)
    assessment = assess(
        text=item.text,
        received_on=local_date(item.received_at),
        today=today,
        status=item.status,
        category=category,
        tone=values.tone,
        urgent_keywords=profile.urgent_keywords,
    )
    if (
        assessment is not None
        and not assessment.by_code
        and {CorrectionField.CATEGORY, CorrectionField.TONE} & values.corrected
    ):
        assessment = replace(assessment, by_human=True)
    sub_label = None
    if category is not None and values.subcategory:
        sub_label = next(
            (s.label for s in category.subcategories if s.key == values.subcategory), None
        )
    responsibility = None
    if assessment is not None:
        corrected = parse_responsible(values.responsible)
        responsibility = (
            Responsibility(corrected, "von einem Menschen korrigiert", "mensch")
            if corrected is not None
            else suggest_responsible(
                profile, category, values.subcategory, is_dunning(item.text or "")
            )
        )
    return InboxRow(
        item=item,
        classification=classification,
        light=light,
        category=category,
        subcategory=values.subcategory,
        subcategory_label=sub_label,
        tone=values.tone,
        assessment=assessment,
        advertising=in_advertising_view(category, assessment),
        responsibility=responsibility,
        corrected=values.corrected,
    )


def list_rows(
    session: Session,
    profile: Profile,
    today: date,
    statuses: list[ItemStatus] | None = None,
    mailbox: str | None = None,
) -> list[InboxRow]:
    """All items (newest first), optionally filtered by status and mailbox."""
    statement = (
        select(InboxItem, Classification)
        .join(Classification, isouter=True)
        .order_by(col(InboxItem.id).desc())
    )
    if statuses:
        statement = statement.where(col(InboxItem.status).in_(statuses))
    if mailbox == NO_MAILBOX:
        statement = statement.where(col(InboxItem.mailbox).is_(None))
    elif mailbox:
        statement = statement.where(InboxItem.mailbox == mailbox)
    pairs = session.exec(statement).all()
    rules: dict[int, list[RuleResult]] = {}
    for result in session.exec(select(RuleResult)).all():
        rules.setdefault(result.item_id, []).append(result)
    corrections = latest_corrections(
        session, [c.id for _, c in pairs if c is not None and c.id is not None]
    )
    return [
        inbox_row(
            item,
            classification,
            traffic_light(rules.get(item.id or 0, [])),
            profile,
            today,
            corrections.get(classification.id or 0, {}) if classification else {},
        )
        for item, classification in pairs
    ]


@dataclass(frozen=True)
class ListView:
    """Rows of the selected view plus the counts for the view and relevance switches."""

    rows: list[InboxRow]
    advertising_count: int
    relevance_counts: dict[Relevance, int]


def select_view(
    rows: list[InboxRow],
    advertising_view: bool,
    relevance: Relevance | None,
    category: str | None,
    responsible: Responsible | None = None,
) -> ListView:
    """Split off advertising (own view, nothing is deleted or moved) and apply filters."""
    advertising_count = sum(row.advertising for row in rows)
    in_view = [row for row in rows if row.advertising == advertising_view]
    if category:
        in_view = [row for row in in_view if row.category and row.category.key == category]
    if responsible is not None:
        in_view = [
            row
            for row in in_view
            if row.responsibility and row.responsibility.responsible == responsible
        ]
    counts = dict.fromkeys(RELEVANCE_ORDER, 0)
    for row in in_view:
        if row.assessment is not None:
            counts[row.assessment.relevance] += 1
    if relevance is not None:
        in_view = [
            row for row in in_view if row.assessment and row.assessment.relevance == relevance
        ]
    return ListView(in_view, advertising_count, counts)
