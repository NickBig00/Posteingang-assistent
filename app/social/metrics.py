"""Pilot metrics of the social media module per month (ROADMAP_pilot P7).

The numbers come from the immutable audit trail, so they stay correct after briefings were
deleted (deletion concept, retention); briefings and drafts that are still stored count as
well, also if they have no audit entry. Months are calendar months in local time
(Europe/Berlin). Only ids, steps, times and cost estimates are read, never content.

Definitions (shown on the page as well):

- Briefings / Beiträge: first appearance of the briefing or draft in the month.
- Freigegeben: drafts whose first approval falls in the month.
- Unverändert freigegeben: approved drafts without a manual text edit and without a revision
  request for the post text before that first approval.
- Zeit bis Freigabe: from the creation of the draft to its first approval (mean).
- Bild-Erzeugungen: successful paid image calls (generations and AI edits, all variants of a
  call count once) with their cost estimate from the audit.
- Text-KI: LLM calls with a response (all modules), cost per call `LLM_COST_PER_CALL_EUR`;
  calls of the offline `fake` provider count but cost nothing.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from sqlmodel import Session, select

from app.core.audit import HUMAN_ACTOR_MODEL
from app.core.images.service import IMAGE_CALL_MARKER
from app.core.llm.costs import FREE_PROVIDERS, llm_cost_per_call_eur
from app.core.models import AuditEntry
from app.social.calendar import to_local
from app.social.drafts import DRAFT_STEP
from app.social.models import Briefing, PostDraft, ReviewDecision, RevisionTarget, as_utc
from app.social.review import EDIT_STEP, REVIEW_STEP
from app.social.revisions import REQUEST_STEP


@dataclass
class MonthMetrics:
    month: str  # "YYYY-MM" (local time)
    briefings: int = 0
    drafts: int = 0
    approved: int = 0
    approved_unchanged: int = 0
    hours_to_approval: list[float] = field(default_factory=list)
    image_calls: int = 0
    image_cost_eur: float = 0.0
    text_calls: int = 0
    text_cost_eur: float = 0.0

    @property
    def unchanged_share(self) -> float | None:
        """Share of approved drafts approved without changes (None without approvals)."""
        return self.approved_unchanged / self.approved if self.approved else None

    @property
    def mean_hours_to_approval(self) -> float | None:
        if not self.hours_to_approval:
            return None
        return sum(self.hours_to_approval) / len(self.hours_to_approval)

    @property
    def total_cost_eur(self) -> float:
        return self.image_cost_eur + self.text_cost_eur


def month_key(moment: datetime) -> str:
    return to_local(moment).strftime("%Y-%m")


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _cost(value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return 0.0
    return float(value) if value > 0 else 0.0


def _first_seen(pairs: Iterable[tuple[int | None, datetime]]) -> dict[int, datetime]:
    first: dict[int, datetime] = {}
    for key, moment in pairs:
        if key is None:
            continue
        moment = as_utc(moment)
        if key not in first or moment < first[key]:
            first[key] = moment
    return first


def _is_image_call(entry: AuditEntry) -> bool:
    return entry.model_params.get(IMAGE_CALL_MARKER) is True


def _is_text_llm_call(entry: AuditEntry) -> bool:
    return (
        entry.model != HUMAN_ACTOR_MODEL
        and not _is_image_call(entry)
        and entry.output_hash is not None
    )


def pilot_metrics(session: Session, cost_per_call_eur: float | None = None) -> list[MonthMetrics]:
    """Metrics per month, newest month first (months without any activity are left out)."""
    rate = llm_cost_per_call_eur() if cost_per_call_eur is None else cost_per_call_eur
    entries = session.exec(select(AuditEntry)).all()
    months: dict[str, MonthMetrics] = {}

    def month(moment: datetime) -> MonthMetrics:
        key = month_key(moment)
        return months.setdefault(key, MonthMetrics(month=key))

    draft_entries = [e for e in entries if e.step == DRAFT_STEP]
    briefing_start = _first_seen(
        [(_int(e.model_params.get("briefing_id")), e.created_at) for e in draft_entries]
        + [(b.id, b.created_at) for b in session.exec(select(Briefing)).all()]
    )
    draft_start = _first_seen(
        [(_int(e.model_params.get("draft_id")), e.created_at) for e in draft_entries]
        + [(d.id, d.created_at) for d in session.exec(select(PostDraft)).all()]
    )
    for moment in briefing_start.values():
        month(moment).briefings += 1
    for moment in draft_start.values():
        month(moment).drafts += 1

    approvals = _first_seen(
        (_int(e.model_params.get("draft_id")), e.created_at)
        for e in entries
        if e.step == REVIEW_STEP and e.model_params.get("decision") == ReviewDecision.APPROVED
    )
    changes = [
        (_int(e.model_params.get("draft_id")), as_utc(e.created_at))
        for e in entries
        if e.step == EDIT_STEP
        or (
            e.step == REQUEST_STEP
            and e.model_params.get("target") == RevisionTarget.POST_TEXT.value
        )
    ]
    for draft_id, approved_at in approvals.items():
        current = month(approved_at)
        current.approved += 1
        if not any(key == draft_id and moment <= approved_at for key, moment in changes):
            current.approved_unchanged += 1
        started = draft_start.get(draft_id)
        if started is not None and started <= approved_at:
            current.hours_to_approval.append((approved_at - started).total_seconds() / 3600)

    for entry in entries:
        if _is_image_call(entry) and entry.error is None:
            current = month(entry.created_at)
            current.image_calls += 1
            current.image_cost_eur += _cost(entry.model_params.get("cost_estimate_eur"))
        elif _is_text_llm_call(entry):
            current = month(entry.created_at)
            current.text_calls += 1
            if entry.model_params.get("provider") not in FREE_PROVIDERS:
                current.text_cost_eur += rate

    return [months[key] for key in sorted(months, reverse=True)]


def format_eur(amount: float) -> str:
    """German notation, two decimals: 1234.5 -> "1.234,50 €"."""
    text = f"{amount:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    return f"{text} €"


def format_share(share: float | None) -> str:
    return "–" if share is None else f"{round(share * 100)} %"


def format_hours(hours: float | None) -> str:
    """Up to 48 hours in hours, longer spans in days (one decimal, German notation)."""
    if hours is None:
        return "–"
    if hours < 48:
        return f"{hours:.1f} Std.".replace(".", ",", 1)
    return f"{hours / 24:.1f} Tage".replace(".", ",", 1)
