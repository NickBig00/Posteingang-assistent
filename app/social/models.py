"""Data model of the social media module (docs/SPEC_social.md, section 7).

The brand profile is configuration (YAML, see `app.social.profiles`), not a table.
Approvals use the shared review decision and the immutable audit trail from `core`.
"""

from datetime import UTC, date, datetime
from enum import StrEnum

from pydantic import JsonValue
from sqlalchemy import JSON, Column, DateTime, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.core.approval import ReviewDecision
from app.core.image_formats import ImageFormat
from app.core.models import timestamp_column, utcnow
from app.core.outcomes import Outcome


def _optional_timestamp_column() -> Column:
    return Column(DateTime(timezone=True), nullable=True)


def as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; all stored timestamps are UTC."""
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class Channel(StrEnum):
    INSTAGRAM_POST = "instagram_post"
    INSTAGRAM_STORY = "instagram_story"
    FACEBOOK = "facebook"
    LINKEDIN = "linkedin"


CHANNEL_LABELS: dict[Channel, str] = {
    Channel.INSTAGRAM_POST: "Instagram-Beitrag",
    Channel.INSTAGRAM_STORY: "Instagram-Story",
    Channel.FACEBOOK: "Facebook-Beitrag",
    Channel.LINKEDIN: "LinkedIn-Beitrag",
}


# Image format used for the JPEG download per channel (SPEC_social 12).
CHANNEL_IMAGE_FORMATS: dict[Channel, ImageFormat] = {
    Channel.INSTAGRAM_POST: ImageFormat.PORTRAIT,
    Channel.INSTAGRAM_STORY: ImageFormat.STORY,
    Channel.FACEBOOK: ImageFormat.PORTRAIT,
    Channel.LINKEDIN: ImageFormat.SQUARE,
}


class PostStatus(StrEnum):
    DRAFT = "draft"
    IN_REVIEW = "in_review"
    # Invalid LLM output after one retry: a person has to write or fix the text.
    NEEDS_MANUAL_REVIEW = "needs_manual_review"
    APPROVED = "approved"
    SCHEDULED = "scheduled"
    PUBLISHED = "published"
    REJECTED = "rejected"


POST_STATUS_LABELS: dict[PostStatus, str] = {
    PostStatus.DRAFT: "Entwurf",
    PostStatus.IN_REVIEW: "In Prüfung",
    PostStatus.NEEDS_MANUAL_REVIEW: "Manuelle Bearbeitung",
    PostStatus.APPROVED: "Freigegeben",
    PostStatus.SCHEDULED: "Geplant",
    PostStatus.PUBLISHED: "Veröffentlicht",
    PostStatus.REJECTED: "Verworfen",
}


# Tone of each status in the shared design system (docs/DESIGN.md, "Töne").
POST_STATUS_TONES: dict[PostStatus, str] = {
    PostStatus.DRAFT: "neutral",
    PostStatus.IN_REVIEW: "warning",
    PostStatus.NEEDS_MANUAL_REVIEW: "error",
    PostStatus.APPROVED: "ok",
    PostStatus.SCHEDULED: "info",
    PostStatus.PUBLISHED: "ok",
    PostStatus.REJECTED: "neutral",
}


class Campaign(SQLModel, table=True):
    """Plan over several weeks for one occasion; every post is approved on its own."""

    # Never reuse the number of a deleted row (SQLite would): audit entries refer to it.
    __table_args__ = {"sqlite_autoincrement": True}

    id: int | None = Field(default=None, primary_key=True)
    name: str
    brand_key: str
    area: str
    occasion_type: str
    # Date of the occasion itself (e.g. start of the course).
    event_date: date
    created_by: str
    created_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())


class Briefing(SQLModel, table=True):
    # Never reuse the number of a deleted row (SQLite would): audit entries refer to it.
    __table_args__ = {"sqlite_autoincrement": True}
    id: int | None = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())
    created_by: str
    brand_key: str
    # Area of the brand profile (e.g. `physio`): decides address form, tone, channels.
    area: str
    # Occasion type of the industry profile (e.g. `kurs`).
    occasion_type: str
    # Key points written by a person (input for the LLM).
    notes: str
    # Hard facts, structured (see `app.social.facts.BriefingFacts`), e.g. {"preis": "19.00"}.
    facts: dict[str, JsonValue] = Field(default_factory=dict, sa_column=Column(JSON))
    channels: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    # Intended publishing date: set by the campaign plan, prefills the date when planning.
    # Older single briefings may still carry a date a person entered.
    desired_date: date | None = None
    campaign_id: int | None = Field(default=None, foreign_key="campaign.id", index=True)
    # Step of the campaign plan (e.g. `erinnerung`); None outside campaigns.
    campaign_step: str | None = None
    # Call to action a person chose from the brand profile; None: the area's default.
    call_to_action: str | None = None


# Instagram shows no text below a story: it only has the image (and the text on it).
IMAGE_ONLY_CHANNELS = frozenset({Channel.INSTAGRAM_STORY})


class PostDraft(SQLModel, table=True):
    # Never reuse the number of a deleted row (SQLite would): audit entries refer to it.
    __table_args__ = {"sqlite_autoincrement": True}
    id: int | None = Field(default=None, primary_key=True)
    briefing_id: int = Field(foreign_key="briefing.id", index=True)
    channel: Channel
    text: str = ""
    hashtags: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    status: PostStatus = Field(default=PostStatus.DRAFT, index=True)
    scheduled_at: datetime | None = Field(default=None, sa_column=_optional_timestamp_column())
    published_at: datetime | None = Field(default=None, sa_column=_optional_timestamp_column())
    # "eingeplant (extern)": a person scheduled the post in the platform's own planner (e.g.
    # LinkedIn). A marker on status `scheduled`, not a status of its own.
    external_scheduled_at: datetime | None = Field(
        default=None, sa_column=_optional_timestamp_column()
    )
    external_scheduled_by: str | None = None
    # Several images in one post (carousel, SPEC_social 14.2): the pages belong to the briefing,
    # each post of an allowed channel switches them on or off.
    carousel_enabled: bool = False
    # Transparency requirement: the text was produced by the LLM (kept after approval as
    # provenance; the label is shown in the UI, never inside the post text).
    is_ai_suggestion: bool = True
    # True once a person changed the text.
    edited_by_human: bool = False
    created_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())

    @property
    def is_scheduled_externally(self) -> bool:
        """Marker "eingeplant (extern)" – only meaningful while the post is scheduled."""
        return self.status == PostStatus.SCHEDULED and self.external_scheduled_at is not None

    @property
    def has_post_text(self) -> bool:
        """False for stories: they consist of the image only."""
        return self.channel not in IMAGE_ONLY_CHANNELS

    @property
    def full_text(self) -> str:
        """Text as published: body plus hashtags (empty for stories, also for older drafts
        that still have a stored text)."""
        if not self.has_post_text:
            return ""
        if not self.hashtags:
            return self.text
        return f"{self.text}\n\n{' '.join(self.hashtags)}" if self.text else " ".join(self.hashtags)


class CheckResult(SQLModel, table=True):
    """Result of one check on one draft; marks the text passage it refers to."""

    id: int | None = Field(default=None, primary_key=True)
    draft_id: int = Field(foreign_key="postdraft.id", index=True)
    check_key: str
    outcome: Outcome
    reason: str
    # Character span in `PostDraft.full_text`; None if the finding has no single passage.
    span_start: int | None = None
    span_end: int | None = None
    excerpt: str | None = None
    # True for findings of the LLM assessment (AI result, labelled in the UI).
    is_ai_assessment: bool = False
    # Warnings that must be confirmed by a person before approval (health claims, persons).
    requires_confirmation: bool = False
    # Errors that only the confirmed consent of the named person lifts (members in a post);
    # the consent is recorded in `confirmed_by`/`confirmed_at`.
    consent_required: bool = False
    confirmed_by: str | None = None
    confirmed_at: datetime | None = Field(default=None, sa_column=_optional_timestamp_column())


class Asset(SQLModel, table=True):
    """Uploaded image of a briefing with the consent of the people shown on it."""

    # Never reuse the number of a deleted row (SQLite would): audit entries refer to it.
    __table_args__ = {"sqlite_autoincrement": True}

    id: int | None = Field(default=None, primary_key=True)
    briefing_id: int = Field(foreign_key="briefing.id", index=True)
    filename: str
    stored_path: str
    media_type: str
    content_hash: str
    uploaded_by: str
    uploaded_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())
    shows_persons: bool = False
    consent_confirmed: bool = False
    consent_by: str | None = None
    consent_at: datetime | None = Field(default=None, sa_column=_optional_timestamp_column())
    # AI image (SPEC_social 13): labelled "KI-generiert"; belongs to one draft.
    ai_generated: bool = False
    # Own photo edited with AI (SPEC_social 13.6): labelled "KI-bearbeitet"; a new image, the
    # original stays. `source_asset_id` points to the image it was made from (no foreign key:
    # the original may be deleted while the edited version stays).
    ai_edited: bool = False
    source_asset_id: int | None = None
    # Hint on the edit instruction (e.g. changing body shapes) that a person must confirm.
    edit_hint: str | None = None
    edit_hint_confirmed_by: str | None = None
    edit_hint_confirmed_at: datetime | None = Field(
        default=None, sa_column=_optional_timestamp_column()
    )
    draft_id: int | None = Field(default=None, foreign_key="postdraft.id", index=True)
    # Copy taken over from another briefing ("Wie Schritt 1", SPEC_social 14.3; no foreign key:
    # the original may be deleted while the copy stays).
    copied_from_asset_id: int | None = None
    # Consent withdrawn: the file is deleted, the entry stays as record until removed.
    consent_revoked_by: str | None = None
    consent_revoked_at: datetime | None = Field(
        default=None, sa_column=_optional_timestamp_column()
    )


class ImageSource(StrEnum):
    UPLOAD = "upload"
    AI = "ai"
    COLOR = "color"


IMAGE_SOURCE_LABELS: dict[ImageSource, str] = {
    ImageSource.UPLOAD: "Eigenes Foto",
    ImageSource.AI: "KI-Bild",
    ImageSource.COLOR: "Farbfläche",
}


class BriefingImage(SQLModel, table=True):
    """The one image of a briefing for all channels (SPEC_social 14.3).

    `asset_id` is the chosen photo (also AI-edited) or AI image; None for a colour fill. With
    `with_text` the rendered post image is the info graphic over it (no foreign key: a deleted
    image shows as a problem instead of breaking the briefing).
    """

    id: int | None = Field(default=None, primary_key=True)
    briefing_id: int = Field(foreign_key="briefing.id", index=True, unique=True)
    source: ImageSource
    asset_id: int | None = None
    with_text: bool = False
    chosen_by: str
    chosen_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())
    # Taken over from another briefing of the campaign ("Wie Schritt 1").
    copied_from_briefing_id: int | None = None


class ImageProposal(SQLModel, table=True):
    """Prompt for AI images of a briefing: AI suggestion, visible and editable by a person.

    `draft_id` is only set on rows from before U6 (images per draft).
    """

    id: int | None = Field(default=None, primary_key=True)
    draft_id: int | None = Field(default=None, foreign_key="postdraft.id", index=True)
    briefing_id: int = Field(foreign_key="briefing.id", index=True)
    prompt: str = ""
    # The current prompt is the unchanged AI suggestion (False once a person edited it).
    prompt_from_ai: bool = True
    image_format: str = "1:1"
    created_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())


class PromptHint(SQLModel, table=True):
    """Hint on an image prompt (people, text, real places …), SPEC_social 13.5.

    Must be confirmed by a person before images are generated from the prompt. A member named
    in the prompt (`consent_required`) needs the confirmed consent of that person instead.
    """

    id: int | None = Field(default=None, primary_key=True)
    draft_id: int | None = Field(default=None, foreign_key="postdraft.id", index=True)
    briefing_id: int | None = Field(default=None, foreign_key="briefing.id", index=True)
    proposal_id: int = Field(foreign_key="imageproposal.id", index=True)
    key: str
    reason: str
    # Hash of the prompt the hint belongs to (a changed prompt needs a new confirmation).
    prompt_hash: str
    consent_required: bool = False
    confirmed_by: str | None = None
    confirmed_at: datetime | None = Field(default=None, sa_column=_optional_timestamp_column())


class ImageCandidate(SQLModel, table=True):
    """One generated variant waiting for a person's choice (deleted after choice/discard)."""

    id: int | None = Field(default=None, primary_key=True)
    proposal_id: int = Field(foreign_key="imageproposal.id", index=True)
    draft_id: int | None = Field(default=None, foreign_key="postdraft.id", index=True)
    briefing_id: int = Field(foreign_key="briefing.id", index=True)
    variant: int
    stored_path: str
    media_type: str
    content_hash: str
    model: str
    created_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())


class InfoGraphic(SQLModel, table=True):
    """Texts of the info graphic of a briefing (SPEC_social 14.1), one per briefing.

    Written by a person or suggested by the AI (then labelled until a person edits them). The
    facts are not stored here: they always come from the briefing. `story` optionally holds a
    shorter set of the same fields for the 9:16 story format.
    """

    id: int | None = Field(default=None, primary_key=True)
    briefing_id: int = Field(foreign_key="briefing.id", index=True, unique=True)
    headline: str = ""
    subline: str = ""
    intro: str = ""
    points: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    closing: str = ""
    story: dict[str, JsonValue] | None = Field(default=None, sa_column=Column(JSON))
    variant: str = "zentriert"
    # Facts shown on the graphic (keys of `FACT_KEYS`); None = all facts of the briefing.
    fact_keys: list[str] | None = Field(default=None, sa_column=Column(JSON))
    is_ai_suggestion: bool = False
    edited_by_human: bool = False
    updated_by: str = ""
    updated_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())


class InfoGraphicCheck(SQLModel, table=True):
    """Check result on the texts of an info graphic (like `CheckResult` for posts)."""

    id: int | None = Field(default=None, primary_key=True)
    graphic_id: int = Field(foreign_key="infographic.id", index=True)
    check_key: str
    outcome: Outcome
    reason: str
    excerpt: str | None = None
    is_ai_assessment: bool = False
    requires_confirmation: bool = False
    consent_required: bool = False
    confirmed_by: str | None = None
    confirmed_at: datetime | None = Field(default=None, sa_column=_optional_timestamp_column())


class CarouselPage(SQLModel, table=True):
    """One page of a carousel post (SPEC_social 14.2), in the order of `position`.

    The pages belong to the briefing; posts switch them on with `PostDraft.carousel_enabled`.
    `kind` "cover": the rendered post image of the briefing (14.3); "info": an info graphic
    page with its own texts (optional background image and facts block); "image": an image of
    the briefing (own photo, AI image, AI-edited photo). `draft_id` only on rows before U6.
    """

    id: int | None = Field(default=None, primary_key=True)
    briefing_id: int | None = Field(default=None, foreign_key="briefing.id", index=True)
    draft_id: int | None = Field(default=None, foreign_key="postdraft.id", index=True)
    position: int
    kind: str = "info"
    texts: dict[str, JsonValue] = Field(default_factory=dict, sa_column=Column(JSON))
    # Image of the page (no foreign key: a deleted image shows as an error on the page).
    asset_id: int | None = None
    show_facts: bool = False
    variant: str = "zentriert"
    is_ai_suggestion: bool = False
    edited_by_human: bool = False


class CarouselCheck(SQLModel, table=True):
    """Check result on the pages of a carousel (like `CheckResult` for the post text)."""

    id: int | None = Field(default=None, primary_key=True)
    briefing_id: int | None = Field(default=None, foreign_key="briefing.id", index=True)
    draft_id: int | None = Field(default=None, foreign_key="postdraft.id", index=True)
    page: int | None = None
    check_key: str
    outcome: Outcome
    reason: str
    is_ai_assessment: bool = False
    requires_confirmation: bool = False
    consent_required: bool = False
    confirmed_by: str | None = None
    confirmed_at: datetime | None = Field(default=None, sa_column=_optional_timestamp_column())


class PublicationStatus(StrEnum):
    # The request to the service is on its way.
    SENDING = "sending"
    SCHEDULED = "scheduled"
    PROCESSING = "processing"
    PUBLISHED = "published"
    FAILED = "failed"
    # Stopped by a person before posting.
    CANCELED = "canceled"
    # No usable answer: a person has to check whether the service took the post.
    UNCLEAR = "unclear"


# While one of these holds, the post must not be posted or planned a second time.
ACTIVE_PUBLICATIONS = frozenset(
    {
        PublicationStatus.SENDING,
        PublicationStatus.SCHEDULED,
        PublicationStatus.PROCESSING,
        PublicationStatus.UNCLEAR,
    }
)


class Publication(SQLModel, table=True):
    """One order of a person to post an approved draft via a publishing service (8.14).

    Holds no post content. A failed or stopped order stays as record; a new one gets the next
    `attempt`, so two simultaneous clicks can never create two orders.
    """

    __table_args__ = (
        UniqueConstraint("draft_id", "attempt", name="uq_publication_draft_attempt"),
        {"sqlite_autoincrement": True},
    )

    id: int | None = Field(default=None, primary_key=True)
    draft_id: int = Field(foreign_key="postdraft.id", index=True)
    attempt: int = 1
    provider: str
    status: PublicationStatus = Field(default=PublicationStatus.SENDING, index=True)
    # None: post right away.
    scheduled_at: datetime | None = Field(default=None, sa_column=_optional_timestamp_column())
    idempotency_key: str
    remote_id: str | None = None
    # The copy at the service is gone (stopped or deletion concept).
    remote_deleted: bool = False
    # The copy must go, but the service could not be reached yet: the sync tries again.
    delete_pending: bool = False
    permalink: str | None = None
    error: str | None = None
    requested_by: str
    requested_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())
    checked_at: datetime | None = Field(default=None, sa_column=_optional_timestamp_column())

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_PUBLICATIONS

    @property
    def in_progress(self) -> bool:
        """Posting right now: the page refreshes itself."""
        return self.status in (PublicationStatus.SENDING, PublicationStatus.PROCESSING)


class RevisionTarget(StrEnum):
    POST_TEXT = "post_text"
    GRAPHIC_TEXT = "graphic_text"
    IMAGE_PROMPT = "image_prompt"
    IMAGE = "image"


REVISION_TARGET_LABELS: dict[RevisionTarget, str] = {
    RevisionTarget.POST_TEXT: "Beitragstext",
    RevisionTarget.GRAPHIC_TEXT: "Grafiktext",
    RevisionTarget.IMAGE_PROMPT: "Bild-Prompt",
    RevisionTarget.IMAGE: "Bild",
}


class RevisionRequest(SQLModel, table=True):
    """A person's instruction "Was soll anders werden?" and the version it produced."""

    id: int | None = Field(default=None, primary_key=True)
    briefing_id: int = Field(foreign_key="briefing.id", index=True)
    draft_id: int | None = Field(default=None, foreign_key="postdraft.id", index=True)
    target: RevisionTarget
    instruction: str
    # Running number of the revision per target (1 = first revision).
    version: int = 1
    # True when the AI delivered a valid new version; False keeps the previous one.
    succeeded: bool = False
    created_by: str
    created_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())


class PostReview(SQLModel, table=True):
    """Human decision on a draft (approve or reject)."""

    id: int | None = Field(default=None, primary_key=True)
    draft_id: int = Field(foreign_key="postdraft.id", index=True)
    decision: ReviewDecision
    reviewer: str
    reviewed_at: datetime = Field(default_factory=utcnow, sa_column=timestamp_column())
