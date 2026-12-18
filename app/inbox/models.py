"""Data model of the inbox module (SPEC section 6)."""

from datetime import date, datetime
from enum import StrEnum

from pydantic import JsonValue
from sqlalchemy import JSON, BigInteger, CheckConstraint, Column, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.core.approval import ReviewDecision
from app.core.models import timestamp_column, utcnow
from app.core.outcomes import Outcome as RuleOutcome


class ItemStatus(StrEnum):
    NEW = "new"
    PROCESSED = "processed"
    NEEDS_MANUAL_REVIEW = "needs_manual_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    DONE = "done"


# German labels for the user interface; the enum values stay technical identifiers.
STATUS_LABELS: dict[ItemStatus, str] = {
    ItemStatus.NEW: "Neu",
    ItemStatus.PROCESSED: "Verarbeitet",
    ItemStatus.NEEDS_MANUAL_REVIEW: "Manuelle Prüfung",
    ItemStatus.APPROVED: "Freigegeben",
    ItemStatus.REJECTED: "Verworfen",
    ItemStatus.DONE: "Erledigt",
}


# Tone of each status in the shared design system (docs/DESIGN.md, "Töne").
STATUS_TONES: dict[ItemStatus, str] = {
    ItemStatus.NEW: "neutral",
    ItemStatus.PROCESSED: "warning",
    ItemStatus.NEEDS_MANUAL_REVIEW: "error",
    ItemStatus.APPROVED: "ok",
    ItemStatus.REJECTED: "neutral",
    ItemStatus.DONE: "ok",
}


class ItemSource(StrEnum):
    UPLOAD = "upload"
    SAMPLE = "sample"
    IMAP = "imap"


class ValidationStatus(StrEnum):
    VALID = "valid"
    INVALID = "invalid"


class InboxItem(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    source: ItemSource
    received_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())
    raw_content_ref: str
    status: ItemStatus = Field(default=ItemStatus.NEW, index=True)
    # Original file name (metadata only; the raw file is stored under its content hash).
    filename: str | None = None
    # SHA-256 of the raw content, used to skip duplicate imports.
    content_hash: str | None = Field(default=None, unique=True, index=True)
    # Normalized plain text (e-mail body, attachments, PDF text); None if not extractable.
    text: str | None = None
    # Name of the mailbox an IMAP item was fetched from, e.g. "info" (ROADMAP M15);
    # None for uploads and sample data.
    mailbox: str | None = Field(default=None, index=True)


class Classification(SQLModel, table=True):
    __table_args__ = (
        CheckConstraint("confidence >= 0 AND confidence <= 1", name="ck_confidence_range"),
    )

    id: int | None = Field(default=None, primary_key=True)
    item_id: int = Field(foreign_key="inboxitem.id", index=True)
    document_type: str
    confidence: float
    # Overview categorisation (ROADMAP M19), AI suggestions like the document type: keys of
    # the profile's categories and the tone of the message. None for older items and
    # profiles without categories. Relevance itself is computed, not stored.
    category: str | None = None
    subcategory: str | None = None
    tone: str | None = None


class Extraction(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    item_id: int = Field(foreign_key="inboxitem.id", index=True)
    fields: dict[str, JsonValue] = Field(default_factory=dict, sa_column=Column(JSON))
    validation_status: ValidationStatus


class AdditionalRequest(SQLModel, table=True):
    """Further request found in the document that the profile fields and reply template do
    not cover (AI result). Shown to the reviewer as a hint; the draft does not answer it."""

    id: int | None = Field(default=None, primary_key=True)
    item_id: int = Field(foreign_key="inboxitem.id", index=True)
    topic: str
    # Transparency requirement: produced by the extraction model.
    is_ai_suggestion: bool = True


class RuleResult(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    item_id: int = Field(foreign_key="inboxitem.id", index=True)
    rule_name: str
    outcome: RuleOutcome
    reason: str
    # Deterministically computed values, e.g. {"vertragsende": "2026-10-31"}.
    data: dict[str, JsonValue] = Field(default_factory=dict, sa_column=Column(JSON))


class Suggestion(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    item_id: int = Field(foreign_key="inboxitem.id", index=True)
    action: str
    draft_text: str | None = None
    # Transparency requirement: every suggestion is flagged as AI-generated.
    is_ai_suggestion: bool = True


class Review(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    item_id: int = Field(foreign_key="inboxitem.id", index=True)
    decision: ReviewDecision
    edited_text: str | None = None
    reviewed_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())
    reviewer: str


class ImapProcessedUid(SQLModel, table=True):
    """Marker for a message the IMAP fetch has already handled (ROADMAP M14).

    New messages are selected by UID instead of the Seen flag, so the fetch never has to
    change the original mailbox. A UID is only meaningful together with the folder's
    UIDVALIDITY; if that changes, the content hash of `InboxItem` prevents duplicates.
    """

    __table_args__ = (
        UniqueConstraint("mailbox", "uidvalidity", "uid", name="uq_imap_processed_uid"),
    )

    id: int | None = Field(default=None, primary_key=True)
    # Pseudonymous key of account and folder (hash), never the login itself.
    mailbox: str = Field(index=True)
    # IMAP numbers are unsigned 32-bit values: BigInteger keeps them safe on PostgreSQL.
    uidvalidity: int = Field(sa_column=Column(BigInteger, nullable=False))
    uid: int = Field(sa_column=Column(BigInteger, nullable=False))
    processed_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())


class ImapMailboxState(SQLModel, table=True):
    """Per-mailbox fetch state (ROADMAP M15): the cut-off date fixed on the first fetch.

    Messages that arrived before `since` are never fetched, so the first run does not pull
    a whole folder with years of mail. The date is stored so later runs (and a changed
    UIDVALIDITY) keep using it, even if the fetch did not run for a while.
    """

    # Same pseudonymous key as `ImapProcessedUid.mailbox` (hash, never the login).
    mailbox: str = Field(primary_key=True)
    # Readable mailbox name from the configuration, e.g. "info".
    name: str
    since: date
    first_fetch_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())


class CorrectionField(StrEnum):
    """Parts of the categorisation a person can correct (ROADMAP M20)."""

    CATEGORY = "category"
    SUBCATEGORY = "subcategory"
    TONE = "tone"
    RESPONSIBLE = "responsible"


class ClassificationCorrection(SQLModel, table=True):
    """A person's correction of one part of the categorisation (ROADMAP M20).

    Kept separately from the AI result: the classification keeps the AI suggestion, and the
    current (not superseded) correction for the same classification and field applies.
    Holds only profile keys (no text, no personal data), so the evaluation of corrections
    survives reprocessing and the deletion of the item: `item_id` and `classification_id`
    are then set to None (SQLite may reuse ids). Who corrected is recorded in the audit
    trail, not here.
    """

    id: int | None = Field(default=None, primary_key=True)
    # No foreign keys: corrections outlive reprocessing (new classification) and deletion.
    item_id: int | None = Field(default=None, index=True)
    classification_id: int | None = Field(default=None, index=True)
    field: CorrectionField
    # Original suggestion (AI value or computed responsibility), kept across corrections.
    suggested_value: str | None = None
    corrected_value: str | None = None
    # True once a later correction of the same field replaces this one.
    superseded: bool = False
    # AI category at the time of the correction, for the evaluation per category.
    suggested_category: str | None = None
    profile_key: str
    created_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())
