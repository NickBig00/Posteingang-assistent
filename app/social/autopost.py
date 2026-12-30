"""Direct posting of an approved post on a person's click: now or at a set time (8.15).

A person decides every single time; there is no rule that posts by itself. What is sent is
exactly what the page shows and the download contains: the approved text and the rendered
images. Results are read back by `app/social/publications.py`.
"""

import hashlib
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from app.core.models import utcnow
from app.social.briefing_image import briefing_image, chosen_asset
from app.social.calendar import local_to_utc
from app.social.carousel import (
    MIN_PAGES,
    CarouselError,
    ai_pages,
    carousel_format,
    pages,
    render_page,
)
from app.social.models import (
    CHANNEL_LABELS,
    Briefing,
    Channel,
    PostDraft,
    PostStatus,
    Publication,
    PublicationStatus,
    as_utc,
)
from app.social.post_image import PostImageError, channel_format, render_post_image
from app.social.profiles import SocialConfig
from app.social.publications import (
    LOCKED,
    PublicationError,
    active_publication,
    audit_publication,
    can_resolve,
    latest_publication,
    latest_publications,
    mark_unclear,
    provider_for,
    record_remote,
    save,
    stop_publication,
    withdraw_publications,
)
from app.social.publishing.base import (
    PublishingError,
    PublishingProvider,
    PublishingUnclearError,
    PublishRequest,
)
from app.social.publishing.factory import get_publishing_provider
from app.social.status import transition

START_STEP = "social.autopost"
RETRY_STEP = "social.autopost_retry"
# The service remembers an idempotency key for 24 hours; stay well below.
RETRY_WINDOW = timedelta(hours=20)
_IMAGE_REQUIRED = frozenset({Channel.INSTAGRAM_POST, Channel.INSTAGRAM_STORY})


def autopost_provider(draft: PostDraft) -> PublishingProvider | None:
    """The provider if this channel can be posted directly, else None (then only by hand)."""
    provider = get_publishing_provider()
    return provider if provider is not None and provider.supports(draft.channel) else None


@dataclass(frozen=True)
class AutopostView:
    """What the page shows about direct posting of one draft."""

    available: bool
    label: str
    test_mode: bool
    publication: Publication | None
    # Nothing else may be done with the post while an order is active.
    locked: bool
    can_start: bool
    can_resolve: bool
    can_retry: bool
    problem: str | None
    made_with_ai: bool

    @property
    def show_state(self) -> bool:
        """Stopped orders need no message; without any order there is nothing to show."""
        publication = self.publication
        return publication is not None and publication.status is not PublicationStatus.CANCELED


def autopost_view(
    session: Session, draft: PostDraft, publication: Publication | None
) -> AutopostView:
    provider = autopost_provider(draft)
    locked = publication is not None and publication.is_active
    open_post = draft.status in (PostStatus.APPROVED, PostStatus.SCHEDULED)
    can_start = provider is not None and open_post and not locked
    label = provider.label if provider else "Postproxy"
    return AutopostView(
        available=provider is not None,
        label=label,
        test_mode=provider is not None and provider.name == "fake",
        publication=publication,
        locked=locked,
        can_start=can_start,
        can_resolve=publication is not None and can_resolve(publication),
        can_retry=publication is not None and open_post and can_retry(publication),
        problem=autopost_problem(session, draft) if can_start else None,
        made_with_ai=can_start and _made_with_ai(session, draft),
    )


def autopost_views(session: Session, drafts: Sequence[PostDraft]) -> dict[int, AutopostView]:
    orders = latest_publications(session, [d.id for d in drafts if d.id is not None])
    return {d.id: autopost_view(session, d, orders.get(d.id)) for d in drafts if d.id is not None}


def _made_with_ai(session: Session, draft: PostDraft) -> bool:
    if draft.carousel_enabled:
        return bool(ai_pages(session, pages(session, draft.briefing_id)))
    asset = chosen_asset(session, draft.briefing_id)
    return asset is not None and (asset.ai_generated or asset.ai_edited)


def _content(session: Session, config: SocialConfig, draft: PostDraft) -> tuple[list[bytes], bool]:
    """Finished images of the post and whether AI made or edited one of them."""
    briefing = session.get(Briefing, draft.briefing_id)
    if briefing is None:
        raise PublicationError("Briefing nicht gefunden.")
    try:
        if draft.carousel_enabled:
            rows = pages(session, draft.briefing_id)
            if len(rows) < MIN_PAGES:
                raise PublicationError(f"Ein Karussell braucht mindestens {MIN_PAGES} Seiten.")
            fmt = carousel_format(draft)
            images = [render_page(session, config, briefing, page, fmt) for page in rows]
            return images, _made_with_ai(session, draft)
        image = render_post_image(session, config, briefing, channel_format(draft))
    except (PostImageError, CarouselError) as error:
        raise PublicationError(str(error)) from error
    if image is None:
        if draft.channel in _IMAGE_REQUIRED:
            raise PublicationError("Instagram braucht ein Bild: Ohne Bild ist kein Posten möglich.")
        return [], False
    return [image.content], _made_with_ai(session, draft)


def autopost_problem(session: Session, draft: PostDraft) -> str | None:
    """Short reason why the buttons are switched off (None: ready)."""
    if draft.channel not in _IMAGE_REQUIRED or draft.carousel_enabled:
        return None
    if briefing_image(session, draft.briefing_id) is None:
        return "Instagram braucht ein Bild. Bitte die Freigabe zurückziehen und eins wählen."
    return None


def start_autopost(
    session: Session,
    config: SocialConfig,
    draft: PostDraft,
    user: str,
    when_local: datetime | None = None,
    now: datetime | None = None,
) -> Publication:
    """Hand an approved post to the service: at once, or for `when_local` (Europe/Berlin).

    Moving a planned post stops the old order first; only then a new one is given.
    """
    now = now or utcnow()
    provider = autopost_provider(draft)
    if provider is None:
        raise PublicationError(
            f"{CHANNEL_LABELS[draft.channel]}: Direktes Posten ist nicht eingerichtet."
        )
    if draft.status not in (PostStatus.APPROVED, PostStatus.SCHEDULED):
        raise PublicationError("Nur freigegebene Beiträge können gepostet werden.")
    when = local_to_utc(when_local) if when_local is not None else None
    if when is not None and when <= now:
        raise PublicationError("Der Termin liegt in der Vergangenheit.")
    # Render first: a problem here must not stop an order that is already planned.
    images, made_with_ai = _content(session, config, draft)
    running = active_publication(session, draft.id or 0)
    if running is not None:
        if running.status is not PublicationStatus.SCHEDULED:
            raise PublicationError(LOCKED)
        stop_publication(session, draft, user)
    previous = latest_publication(session, draft.id or 0)
    publication = Publication(
        draft_id=draft.id or 0,
        attempt=previous.attempt + 1 if previous else 1,
        provider=provider.name,
        scheduled_at=when,
        idempotency_key=uuid.uuid4().hex,
        requested_by=user,
        requested_at=now,
    )
    session.add(publication)
    try:
        session.commit()
    except IntegrityError as error:  # a second click at the same moment
        session.rollback()
        raise PublicationError(LOCKED) from error
    session.refresh(publication)
    audit_publication(
        session,
        publication,
        START_STEP,
        user,
        mode="now" if when is None else "scheduled",
        scheduled_at=when.isoformat() if when else None,
        channel=draft.channel.value,
        made_with_ai=made_with_ai,
        text_hash=hashlib.sha256(draft.full_text.encode()).hexdigest(),
        image_hashes=[hashlib.sha256(image).hexdigest() for image in images],
    )
    _send(session, provider, draft, publication, images, made_with_ai)
    return publication


def _send(
    session: Session,
    provider: PublishingProvider,
    draft: PostDraft,
    publication: Publication,
    images: list[bytes],
    made_with_ai: bool,
    *,
    repeated: bool = False,
) -> None:
    """`repeated`: an earlier request may have arrived, so a refusal now proves nothing."""
    scheduled_at = as_utc(publication.scheduled_at) if publication.scheduled_at else None
    request = PublishRequest(
        channel=draft.channel,
        text=draft.full_text,
        images=images,
        scheduled_at=scheduled_at,
        made_with_ai=made_with_ai,
        idempotency_key=publication.idempotency_key,
    )
    try:
        remote = provider.publish(request)
    except PublishingError as error:
        if not repeated and not isinstance(error, PublishingUnclearError):
            publication.status, publication.error = PublicationStatus.FAILED, str(error)
            save(session, publication)
            raise PublicationError(f"Nicht gepostet. {error}") from error
        mark_unclear(session, publication, str(error))
        raise PublicationError(
            f"{error} Es ist unklar, ob der Beitrag angekommen ist. Bitte unten klären."
        ) from error
    session.refresh(draft)
    if draft.status in (PostStatus.APPROVED, PostStatus.SCHEDULED):
        draft.scheduled_at = scheduled_at or as_utc(publication.requested_at)
        draft.external_scheduled_at = draft.external_scheduled_by = None
        transition(session, draft, PostStatus.SCHEDULED)
        record_remote(session, publication, remote)
        return
    # The consent for the image was withdrawn while the request was on its way.
    record_remote(session, publication, remote)
    withdraw_publications(session, [draft.id or 0])
    raise PublicationError("Die Freigabe wurde inzwischen aufgehoben; das Posten wird gestoppt.")


def can_retry(publication: Publication, now: datetime | None = None) -> bool:
    """The same request may be repeated without the risk of a double post."""
    return (
        publication.status is PublicationStatus.UNCLEAR
        and publication.remote_id is None
        and not publication.delete_pending
        and as_utc(publication.requested_at) > (now or utcnow()) - RETRY_WINDOW
        and provider_for(publication) is not None
    )


def retry_unclear(
    session: Session, config: SocialConfig, draft: PostDraft, user: str, now: datetime | None = None
) -> None:
    """Repeat an unanswered request with the same key: the service never posts it twice."""
    publication = active_publication(session, draft.id or 0)
    provider = provider_for(publication) if publication is not None else None
    if publication is None or provider is None or not can_retry(publication, now):
        raise PublicationError("Erneut senden ist hier nicht möglich.")
    if draft.status not in (PostStatus.APPROVED, PostStatus.SCHEDULED):
        raise PublicationError("Nur freigegebene Beiträge können gepostet werden.")
    images, made_with_ai = _content(session, config, draft)
    publication.status, publication.error = PublicationStatus.SENDING, None
    save(session, publication)
    audit_publication(session, publication, RETRY_STEP, user)
    _send(session, provider, draft, publication, images, made_with_ai, repeated=True)
