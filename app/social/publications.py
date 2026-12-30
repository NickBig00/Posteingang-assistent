"""State of the orders to a publishing service: reading, stopping, syncing, deleting (8.15).

Rules:
- An active order locks the post: no second order, no manual planning, no withdrawal of the
  approval until a person stopped it.
- The result (posted, failed) is read from the service; the system only records it. The
  decision to post was a person's click (`app/social/autopost.py`).
- Copies at the service are deleted with the post here (deletion concept) and at once when a
  consent is withdrawn.
"""

import logging
import threading
from collections.abc import Sequence
from datetime import datetime, timedelta

from pydantic import JsonValue
from sqlalchemy import Engine
from sqlmodel import Session, col, delete, or_, select

from app.core.audit import write_human_audit_entry
from app.core.models import utcnow
from app.social.models import (
    ACTIVE_PUBLICATIONS,
    PostDraft,
    PostStatus,
    Publication,
    PublicationStatus,
    as_utc,
)
from app.social.publishing.base import (
    PublishingError,
    PublishingGoneError,
    PublishingProvider,
    RemotePost,
    RemoteStatus,
)
from app.social.publishing.factory import get_publishing_provider
from app.social.status import transition

logger = logging.getLogger(__name__)

RESULT_STEP = "social.autopost_result"
STOP_STEP = "social.autopost_stop"
RESOLVE_STEP = "social.autopost_resolve"
REMOTE_DELETE_STEP = "social.autopost_remote_delete"
SYSTEM_ACTOR = "system"

LOCKED = (
    "Der Beitrag ist zum automatischen Posten übergeben. Bitte zuerst „Automatisches Posten "
    "stoppen“."
)

SYNC_SECONDS = 30
# A planned post is only checked now and then before it is due (e.g. rejected image).
EARLY_CHECK = timedelta(minutes=15)
IDLE_CHECK = timedelta(hours=1)
# A request that never finished (e.g. restart in between) needs a person's check.
SENDING_TIMEOUT = timedelta(minutes=10)


class PublicationError(ValueError):
    """Not possible in the current state (German message for the UI)."""


def audit_publication(
    session: Session, publication: Publication, step: str, user: str, **details: JsonValue
) -> None:
    draft = session.get(PostDraft, publication.draft_id)
    write_human_audit_entry(
        session,
        item_id=None,
        step=step,
        actor=user,
        details={
            "briefing_id": draft.briefing_id if draft else None,
            "draft_id": publication.draft_id,
            "publication_id": publication.id,
            "provider": publication.provider,
            **details,
        },
    )


def save(session: Session, publication: Publication) -> None:
    session.add(publication)
    session.commit()
    session.refresh(publication)


# --- reading ---


def latest_publication(session: Session, draft_id: int) -> Publication | None:
    return session.exec(
        select(Publication)
        .where(Publication.draft_id == draft_id)
        .order_by(col(Publication.attempt).desc())
    ).first()


def latest_publications(session: Session, draft_ids: Sequence[int]) -> dict[int, Publication]:
    rows = session.exec(
        select(Publication)
        .where(col(Publication.draft_id).in_(draft_ids))
        .order_by(col(Publication.attempt))
    ).all()
    return {row.draft_id: row for row in rows}


def active_publication(session: Session, draft_id: int) -> Publication | None:
    publication = latest_publication(session, draft_id)
    return publication if publication is not None and publication.is_active else None


def provider_for(publication: Publication) -> PublishingProvider | None:
    """The configured provider, if the order was given to it."""
    provider = get_publishing_provider()
    return provider if provider is not None and provider.name == publication.provider else None


# --- results ---


def record_remote(
    session: Session, publication: Publication, remote: RemotePost, now: datetime | None = None
) -> None:
    """Store the state the service reports; a posted draft becomes `published`."""
    now = now or utcnow()
    before = publication.status
    publication.remote_id = remote.remote_id
    publication.status = PublicationStatus(remote.status.value)
    publication.permalink = remote.permalink or publication.permalink
    publication.error = remote.error
    publication.checked_at = now
    save(session, publication)
    if publication.status is before:
        return
    if publication.status is PublicationStatus.PUBLISHED:
        draft = session.get(PostDraft, publication.draft_id)
        if draft is not None and draft.status is PostStatus.SCHEDULED:
            draft.published_at = remote.posted_at or now
            transition(session, draft, PostStatus.PUBLISHED)
    if publication.status in (PublicationStatus.PUBLISHED, PublicationStatus.FAILED):
        audit_publication(
            session, publication, RESULT_STEP, SYSTEM_ACTOR, result=publication.status.value
        )


# --- stopping ---


def _stop_remote(provider: PublishingProvider, remote_id: str) -> RemotePost | None:
    """Delete a post that is not out yet. Returns its state if it is too late to stop it."""
    try:
        remote = provider.fetch(remote_id)
    except PublishingGoneError:
        return None
    if remote.status in (RemoteStatus.PROCESSING, RemoteStatus.PUBLISHED):
        return remote
    provider.delete(remote_id)
    return None


def _mark_canceled(session: Session, publication: Publication) -> None:
    publication.status = PublicationStatus.CANCELED
    publication.remote_deleted = publication.remote_id is not None
    publication.delete_pending = False
    save(session, publication)


def stop_publication(session: Session, draft: PostDraft, user: str) -> None:
    """A person stops a planned order. Only recorded as stopped once the service confirmed."""
    publication = active_publication(session, draft.id or 0)
    if publication is None or publication.status is not PublicationStatus.SCHEDULED:
        raise PublicationError("Es gibt kein geplantes automatisches Posten, das man stoppen kann.")
    provider = provider_for(publication)
    if provider is None or publication.remote_id is None:
        raise PublicationError(
            "Direktes Posten ist nicht eingerichtet: Bitte den Beitrag beim Dienst selbst stoppen."
        )
    try:
        too_late = _stop_remote(provider, publication.remote_id)
    except PublishingError as error:
        raise PublicationError(
            f"Nicht gestoppt, der Beitrag bleibt geplant. {error} Bitte erneut versuchen."
        ) from error
    if too_late is not None:
        record_remote(session, publication, too_late)
        raise PublicationError("Zu spät zum Stoppen: Der Beitrag wird gerade gepostet.")
    _mark_canceled(session, publication)
    audit_publication(session, publication, STOP_STEP, user)


def can_resolve(publication: Publication) -> bool:
    """A person may settle the order by hand: nobody else can tell what happened to it."""
    if not publication.is_active or publication.status is PublicationStatus.SENDING:
        return False
    return publication.status is PublicationStatus.UNCLEAR or provider_for(publication) is None


def resolve_publication(session: Session, draft: PostDraft, posted: bool, user: str) -> None:
    """A person looked on the platform and at the service and says what happened."""
    publication = active_publication(session, draft.id or 0)
    if publication is None or not can_resolve(publication):
        raise PublicationError("Hier gibt es nichts zu klären.")
    if posted:
        publication.status = PublicationStatus.PUBLISHED
        save(session, publication)
        if draft.status is PostStatus.SCHEDULED:
            draft.published_at = utcnow()
            transition(session, draft, PostStatus.PUBLISHED)
    else:
        publication.status = PublicationStatus.CANCELED
        save(session, publication)
    audit_publication(session, publication, RESOLVE_STEP, user, posted=posted)


# --- deletion ---


def _process_pending_deletion(session: Session, publication: Publication) -> None:
    """Remove the copy at the service, stopping it if it is still planned. Keeps the order
    marked while that is not possible."""
    provider = provider_for(publication)
    if provider is None or publication.remote_id is None:
        return
    try:
        if publication.is_active:
            running = _stop_remote(provider, publication.remote_id)
            if running is None:
                _mark_canceled(session, publication)
                audit_publication(session, publication, STOP_STEP, SYSTEM_ACTOR)
                return
            record_remote(session, publication, running)
            if publication.is_active:
                return
        provider.delete(publication.remote_id)
    except PublishingError:
        logger.warning("publication %s: remote deletion pending", publication.id)
        return
    publication.remote_deleted, publication.delete_pending = True, False
    save(session, publication)
    audit_publication(session, publication, REMOTE_DELETE_STEP, SYSTEM_ACTOR)


def withdraw_publications(session: Session, draft_ids: Sequence[int]) -> None:
    """Consent withdrawn: stop planned orders and delete the copies at the service.

    Never fails: what cannot be reached now stays marked and is tried again by the sync.
    """
    rows = session.exec(
        select(Publication)
        .where(col(Publication.draft_id).in_(draft_ids))
        .where(col(Publication.remote_deleted).is_(False))
    ).all()
    for publication in rows:
        if publication.remote_id is None and not publication.is_active:
            continue
        publication.delete_pending = True
        save(session, publication)
        _process_pending_deletion(session, publication)


def delete_publications(session: Session, draft_ids: Sequence[int]) -> None:
    """Deletion concept: delete the copies at the service, then the orders.

    Raises `PublicationError` (nothing deleted here) while an order is active or the service
    does not confirm, so no copy is forgotten.
    """
    rows = session.exec(select(Publication).where(col(Publication.draft_id).in_(draft_ids))).all()
    if not rows:
        return
    if any(row.is_active for row in rows):
        raise PublicationError(LOCKED)
    for row in rows:
        if row.remote_id is None or row.remote_deleted:
            continue
        provider = provider_for(row)
        if provider is None:
            # Direct posting was switched off: the account there is closed or cleaned by hand.
            audit_publication(session, row, REMOTE_DELETE_STEP, SYSTEM_ACTOR, skipped=True)
            continue
        try:
            provider.delete(row.remote_id)
        except PublishingError as error:
            raise PublicationError(
                f"Nicht gelöscht: Die Kopie bei {provider.label} ließ sich nicht löschen. {error}"
            ) from error
        row.remote_deleted = True
        save(session, row)
    session.exec(delete(Publication).where(col(Publication.draft_id).in_(draft_ids)))  # type: ignore[call-overload]
    session.commit()


# --- sync ---


def _due(publication: Publication, now: datetime) -> bool:
    if publication.status is not PublicationStatus.SCHEDULED:
        return True
    if publication.scheduled_at is not None and as_utc(publication.scheduled_at) <= now:
        return True
    if as_utc(publication.requested_at) > now - EARLY_CHECK or publication.checked_at is None:
        return True
    return as_utc(publication.checked_at) < now - IDLE_CHECK


def sync_publications(session: Session, now: datetime | None = None) -> int:
    """Read the state of open orders from the service; returns how many were checked."""
    now = now or utcnow()
    rows = session.exec(
        select(Publication).where(
            or_(
                col(Publication.status).in_(ACTIVE_PUBLICATIONS),
                col(Publication.delete_pending).is_(True),
            )
        )
    ).all()
    checked = 0
    for publication in rows:
        if publication.delete_pending and publication.remote_id is not None:
            _process_pending_deletion(session, publication)
            continue
        if publication.remote_id is None:
            stale = as_utc(publication.requested_at) < now - SENDING_TIMEOUT
            if publication.status is PublicationStatus.SENDING and stale:
                mark_unclear(session, publication, "Die Übergabe wurde unterbrochen.")
            continue
        provider = provider_for(publication)
        if publication.status is PublicationStatus.UNCLEAR or provider is None:
            continue
        if not _due(publication, now):
            continue
        checked += 1
        try:
            remote = provider.fetch(publication.remote_id)
        except PublishingGoneError:
            session.refresh(publication)
            if publication.is_active:
                mark_unclear(
                    session, publication, f"{provider.label} kennt den Beitrag nicht mehr."
                )
            continue
        except PublishingError:
            logger.warning("publication %s: state not available", publication.id)
            continue
        # A person may have stopped it while the answer was on its way.
        session.refresh(publication)
        if publication.is_active:
            record_remote(session, publication, remote, now)
    return checked


def mark_unclear(session: Session, publication: Publication, reason: str) -> None:
    publication.status = PublicationStatus.UNCLEAR
    publication.error = reason
    save(session, publication)
    # Visible in the calendar and in the to-dos until a person settled it.
    draft = session.get(PostDraft, publication.draft_id)
    if draft is not None and draft.status is PostStatus.APPROVED:
        draft.scheduled_at = publication.scheduled_at or publication.requested_at
        transition(session, draft, PostStatus.SCHEDULED)
    audit_publication(
        session, publication, RESULT_STEP, SYSTEM_ACTOR, result=publication.status.value
    )


class PublicationSync:
    """Background thread of the application that keeps the state up to date."""

    def __init__(self, engine: Engine, seconds: float = SYNC_SECONDS) -> None:
        self._engine = engine
        self._seconds = seconds
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="publication-sync", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5)

    def _run(self) -> None:
        while not self._stop.wait(self._seconds):
            try:
                with Session(self._engine) as session:
                    sync_publications(session)
            except Exception as error:  # noqa: BLE001 - the loop must survive any single failure
                # Only the type: messages could contain data of a post.
                logger.error("publication sync failed: %s", type(error).__name__)


def start_publication_sync(engine: Engine) -> PublicationSync | None:
    """Start the sync if direct posting is configured."""
    if get_publishing_provider() is None:
        return None
    sync = PublicationSync(engine)
    sync.start()
    return sync
