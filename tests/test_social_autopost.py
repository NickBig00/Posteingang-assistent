"""Direct posting via a publishing service (ENTSCHEIDUNGEN 8.14). No real service is called."""

import json
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.models import AuditEntry, utcnow
from app.core.provider_errors import ProviderConfigError
from app.main import app
from app.social import autopost, publications
from app.social.autopost import can_retry, retry_unclear, start_autopost
from app.social.calendar import (
    CalendarError,
    mark_scheduled_externally,
    publish_draft,
    schedule_draft,
    unschedule_draft,
)
from app.social.llm.client import SocialLLMClient
from app.social.models import (
    Asset,
    Briefing,
    Channel,
    PostDraft,
    PostStatus,
    Publication,
    PublicationStatus,
    as_utc,
)
from app.social.overview import social_overview
from app.social.publications import (
    PublicationError,
    PublicationSync,
    latest_publication,
    resolve_publication,
    start_publication_sync,
    stop_publication,
    sync_publications,
)
from app.social.publishing.base import (
    PublishingError,
    PublishingGoneError,
    PublishingProvider,
    PublishingUnclearError,
    PublishRequest,
    RemotePost,
    RemoteStatus,
)
from app.social.publishing.factory import get_publishing_provider, publishing_problems
from app.social.publishing.postproxy import PostproxyProvider
from app.social.retention import delete_briefing, delete_campaign, delete_draft, purge_expired
from app.social.review import ReviewNotAllowedError, approve_draft, reject_draft
from app.social.web import get_social_client, get_social_config
from tests.social_helpers import demo_config, scripted
from tests.test_social_publishing import _approved, _with_image

CONFIG = demo_config()
WHEN = datetime(2099, 1, 12, 10, 30)
WHEN_UTC = datetime(2099, 1, 12, 9, 30, tzinfo=UTC)


class RecordingProvider(PublishingProvider):
    """In-memory service: records requests, results are set by the test."""

    name = "fake"
    label = "Test-Anbieter"

    def __init__(self) -> None:
        self.requests: list[PublishRequest] = []
        self.posts: dict[str, RemotePost] = {}
        self.deleted: list[str] = []
        self.publish_error: PublishingError | None = None
        self.delete_error: PublishingError | None = None
        self.fetch_error: PublishingError | None = None

    def supports(self, channel: Channel) -> bool:
        return channel is not Channel.LINKEDIN

    def publish(self, request: PublishRequest) -> RemotePost:
        self.requests.append(request)
        if self.publish_error:
            raise self.publish_error
        status = RemoteStatus.SCHEDULED if request.scheduled_at else RemoteStatus.PROCESSING
        remote = RemotePost(f"r{len(self.requests)}", status)
        self.posts[remote.remote_id] = remote
        return remote

    def fetch(self, remote_id: str) -> RemotePost:
        if self.fetch_error:
            raise self.fetch_error
        if remote_id not in self.posts:
            raise PublishingGoneError("unbekannt")
        return self.posts[remote_id]

    def delete(self, remote_id: str) -> None:
        if self.delete_error:
            raise self.delete_error
        self.deleted.append(remote_id)
        self.posts.pop(remote_id, None)

    def set(self, remote_id: str, status: RemoteStatus, **values: object) -> None:
        self.posts[remote_id] = RemotePost(remote_id, status, **values)  # type: ignore[arg-type]


@pytest.fixture
def provider(monkeypatch: pytest.MonkeyPatch) -> RecordingProvider:
    recording = RecordingProvider()
    monkeypatch.setattr(autopost, "get_publishing_provider", lambda: recording)
    monkeypatch.setattr(publications, "get_publishing_provider", lambda: recording)
    return recording


@pytest.fixture
def social_client(client: TestClient) -> Iterator[TestClient]:
    app.dependency_overrides[get_social_client] = lambda: SocialLLMClient(scripted())
    app.dependency_overrides[get_social_config] = demo_config
    yield client


def _ready(
    session: Session, raw_dir: Path, channel: Channel = Channel.INSTAGRAM_POST, **flags: bool
) -> PostDraft:
    draft, _ = _with_image(session, raw_dir, channel, **flags)
    approve_draft(session, draft, "demo", CONFIG)
    return draft


def _latest(session: Session, draft: PostDraft) -> Publication:
    publication = latest_publication(session, draft.id or 0)
    assert publication is not None
    return publication


def _steps(session: Session) -> list[str]:
    return [e.step for e in session.exec(select(AuditEntry).order_by(AuditEntry.id)).all()]  # type: ignore[arg-type]


# --- posting now ---


def test_post_now_until_published(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)

    start_autopost(session, CONFIG, draft, "demo")

    (request,) = provider.requests
    assert request.text == draft.full_text and request.scheduled_at is None
    assert len(request.images) == 1 and request.images[0].startswith(b"\xff\xd8")
    assert request.idempotency_key and not request.made_with_ai
    assert draft.status is PostStatus.SCHEDULED
    assert _latest(session, draft).in_progress

    posted = datetime(2026, 12, 30, 18, 0, tzinfo=UTC)
    link = "https://www.instagram.com/p/beispiel/"
    provider.set("r1", RemoteStatus.PUBLISHED, permalink=link, posted_at=posted)
    assert sync_publications(session) == 1

    session.refresh(draft)
    assert draft.status is PostStatus.PUBLISHED
    assert draft.published_at is not None and as_utc(draft.published_at) == posted
    assert _latest(session, draft).permalink == link
    assert sync_publications(session) == 0


def test_audit_records_who_and_only_hashes(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)
    start_autopost(session, CONFIG, draft, "redaktion")

    entry = session.exec(select(AuditEntry).where(AuditEntry.step == autopost.START_STEP)).one()
    assert entry.model_params["actor"] == "redaktion"
    assert entry.model_params["mode"] == "now"
    assert len(entry.model_params["image_hashes"]) == 1  # type: ignore[arg-type]
    assert draft.text[:20] not in json.dumps(entry.model_params)


@pytest.mark.parametrize("status", ["draft", "in_review", "rejected", "published"])
def test_only_approved_posts(
    session: Session, raw_dir: Path, provider: RecordingProvider, status: str
) -> None:
    draft, _ = _with_image(session, raw_dir)
    draft.status = PostStatus(status)
    session.add(draft)
    session.commit()

    with pytest.raises(PublicationError, match="freigegebene"):
        start_autopost(session, CONFIG, draft, "demo")
    assert provider.requests == []


def test_instagram_needs_an_image_facebook_does_not(
    session: Session, provider: RecordingProvider
) -> None:
    with pytest.raises(PublicationError, match="Bild"):
        start_autopost(session, CONFIG, _approved(session), "demo")
    assert provider.requests == []

    start_autopost(session, CONFIG, _approved(session, Channel.FACEBOOK), "demo")
    assert provider.requests[0].images == []


def test_story_is_sent_without_text(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir, Channel.INSTAGRAM_STORY)
    start_autopost(session, CONFIG, draft, "demo")
    assert provider.requests[0].text == ""


def test_ai_image_is_labelled(session: Session, raw_dir: Path, provider: RecordingProvider) -> None:
    draft, asset_id = _with_image(session, raw_dir)
    asset = session.get(Asset, asset_id)
    assert asset is not None
    asset.ai_edited = True
    session.add(asset)
    session.commit()
    approve_draft(session, draft, "demo", CONFIG)

    start_autopost(session, CONFIG, draft, "demo")

    assert provider.requests[0].made_with_ai


def test_linkedin_and_switched_off_stay_manual(session: Session, raw_dir: Path) -> None:
    assert get_publishing_provider() is None
    with pytest.raises(PublicationError, match="nicht eingerichtet"):
        start_autopost(session, CONFIG, _ready(session, raw_dir), "demo")


# --- planning, moving, stopping ---


def test_schedule_uses_local_time(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)
    start_autopost(session, CONFIG, draft, "demo", WHEN)

    assert provider.requests[0].scheduled_at == WHEN_UTC
    assert draft.scheduled_at is not None and as_utc(draft.scheduled_at) == WHEN_UTC
    assert _latest(session, draft).status is PublicationStatus.SCHEDULED


def test_past_date_is_refused(session: Session, raw_dir: Path, provider: RecordingProvider) -> None:
    with pytest.raises(PublicationError, match="Vergangenheit"):
        start_autopost(session, CONFIG, _ready(session, raw_dir), "demo", datetime(2020, 1, 1))
    assert provider.requests == []


def test_moving_stops_the_old_order_first(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)
    start_autopost(session, CONFIG, draft, "demo", WHEN)
    start_autopost(session, CONFIG, draft, "demo", WHEN + timedelta(days=1))

    assert provider.deleted == ["r1"] and list(provider.posts) == ["r2"]
    assert _latest(session, draft).attempt == 2
    keys = {r.idempotency_key for r in provider.requests}
    assert len(keys) == 2


def test_moving_fails_safely_when_the_old_order_cannot_be_stopped(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)
    start_autopost(session, CONFIG, draft, "demo", WHEN)
    provider.delete_error = PublishingError("nicht erreichbar.")

    with pytest.raises(PublicationError, match="bleibt geplant"):
        start_autopost(session, CONFIG, draft, "demo", WHEN + timedelta(days=1))

    assert len(provider.requests) == 1
    assert _latest(session, draft).status is PublicationStatus.SCHEDULED


def test_stop(session: Session, raw_dir: Path, provider: RecordingProvider) -> None:
    draft = _ready(session, raw_dir)
    start_autopost(session, CONFIG, draft, "demo", WHEN)
    stop_publication(session, draft, "demo")

    assert provider.deleted == ["r1"]
    assert _latest(session, draft).status is PublicationStatus.CANCELED
    assert publications.STOP_STEP in _steps(session)


def test_too_late_to_stop(session: Session, raw_dir: Path, provider: RecordingProvider) -> None:
    """Deleting a post that is on its way would only hide it, not stop it."""
    draft = _ready(session, raw_dir)
    start_autopost(session, CONFIG, draft, "demo", WHEN)
    provider.set("r1", RemoteStatus.PROCESSING)

    with pytest.raises(PublicationError, match="Zu spät"):
        stop_publication(session, draft, "demo")
    assert provider.deleted == []
    assert _latest(session, draft).status is PublicationStatus.PROCESSING


def test_active_order_locks_everything_else(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)
    start_autopost(session, CONFIG, draft, "demo", WHEN)

    actions: list[Callable[[], object]] = [
        lambda: schedule_draft(session, draft, WHEN, "demo"),
        lambda: unschedule_draft(session, draft, "demo"),
        lambda: publish_draft(session, draft, "demo"),
        lambda: mark_scheduled_externally(session, draft, "demo"),
        lambda: reject_draft(session, draft, "demo"),
        lambda: delete_draft(session, draft.id or 0, "demo"),
        lambda: delete_briefing(session, draft.briefing_id, "demo"),
    ]
    for action in actions:
        with pytest.raises((CalendarError, ReviewNotAllowedError, PublicationError)):
            action()
    assert session.get(PostDraft, draft.id) is not None

    provider.set("r1", RemoteStatus.PROCESSING)
    sync_publications(session, now=WHEN_UTC)
    with pytest.raises(PublicationError):
        start_autopost(session, CONFIG, draft, "demo")
    assert len(provider.requests) == 1


# --- failures ---


def test_refused_post_can_be_tried_again(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)
    provider.publish_error = PublishingError("Limit erreicht.")
    with pytest.raises(PublicationError, match="Nicht gepostet. Limit"):
        start_autopost(session, CONFIG, draft, "demo")
    assert draft.status is PostStatus.APPROVED
    assert _latest(session, draft).status is PublicationStatus.FAILED

    provider.publish_error = None
    start_autopost(session, CONFIG, draft, "demo")
    assert _latest(session, draft).attempt == 2


def test_failed_result_is_a_todo_and_allows_manual_posting(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)
    soon = (utcnow() + timedelta(days=3)).replace(tzinfo=None)
    start_autopost(session, CONFIG, draft, "demo", soon)
    assert social_overview(session).todos == []
    provider.set("r1", RemoteStatus.FAILED, error="Konto getrennt")
    sync_publications(session)

    (todo,) = social_overview(session).todos
    assert todo.badge == "nicht gepostet"
    assert _latest(session, draft).error == "Konto getrennt"
    publish_draft(session, draft, "demo")
    assert draft.status is PostStatus.PUBLISHED


def _unclear(session: Session, raw_dir: Path, provider: RecordingProvider) -> PostDraft:
    draft = _ready(session, raw_dir)
    provider.publish_error = PublishingUnclearError("Keine Antwort.")
    with pytest.raises(PublicationError, match="unklar"):
        start_autopost(session, CONFIG, draft, "demo")
    assert _latest(session, draft).status is PublicationStatus.UNCLEAR
    return draft


def test_unclear_retry_uses_the_same_key(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _unclear(session, raw_dir, provider)
    with pytest.raises(PublicationError):  # no second order next to the unclear one
        start_autopost(session, CONFIG, draft, "demo")

    provider.publish_error = None
    retry_unclear(session, CONFIG, draft, "demo")

    first, second = provider.requests
    assert first.idempotency_key == second.idempotency_key
    assert _latest(session, draft).status is PublicationStatus.PROCESSING


def test_refusal_after_an_unclear_attempt_stays_unclear(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _unclear(session, raw_dir, provider)
    provider.publish_error = PublishingError("nicht erreichbar.")
    with pytest.raises(PublicationError, match="unklar"):
        retry_unclear(session, CONFIG, draft, "demo")
    assert _latest(session, draft).status is PublicationStatus.UNCLEAR


def test_no_retry_once_the_key_may_be_forgotten(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _unclear(session, raw_dir, provider)
    later = utcnow() + timedelta(hours=21)
    assert not can_retry(_latest(session, draft), later)
    with pytest.raises(PublicationError):
        retry_unclear(session, CONFIG, draft, "demo", now=later)


@pytest.mark.parametrize("posted", [True, False])
def test_a_person_settles_an_unclear_order(
    session: Session, raw_dir: Path, provider: RecordingProvider, posted: bool
) -> None:
    draft = _unclear(session, raw_dir, provider)
    resolve_publication(session, draft, posted, "demo")

    assert draft.status is (PostStatus.PUBLISHED if posted else PostStatus.SCHEDULED)
    assert not _latest(session, draft).is_active


def test_interrupted_request_becomes_unclear(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)
    session.add(
        Publication(draft_id=draft.id or 0, provider="fake", idempotency_key="k", requested_by="d")
    )
    session.commit()
    sync_publications(session)
    assert _latest(session, draft).status is PublicationStatus.SENDING
    sync_publications(session, now=utcnow() + timedelta(minutes=11))
    assert _latest(session, draft).status is PublicationStatus.UNCLEAR
    assert draft.status is PostStatus.SCHEDULED  # visible in the calendar


def test_sync_survives_errors_and_unknown_posts(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)
    start_autopost(session, CONFIG, draft, "demo")
    provider.fetch_error = PublishingError("nicht erreichbar.")
    sync_publications(session)
    assert _latest(session, draft).status is PublicationStatus.PROCESSING
    provider.fetch_error = None
    provider.posts.clear()
    sync_publications(session)
    assert _latest(session, draft).status is PublicationStatus.UNCLEAR


def test_planned_posts_are_checked_rarely_before_they_are_due(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    start_autopost(session, CONFIG, _ready(session, raw_dir), "demo", WHEN)
    later = utcnow() + timedelta(minutes=30)
    assert sync_publications(session) == 1  # right after planning: is the image accepted?
    assert sync_publications(session, now=later) == 0
    assert sync_publications(session, now=later + timedelta(hours=1)) == 1
    assert sync_publications(session, now=WHEN_UTC) == 1


# --- consent and deletion concept ---


def _asset_of(session: Session, draft: PostDraft) -> Asset:
    return session.exec(select(Asset).where(Asset.briefing_id == draft.briefing_id)).one()


def test_withdrawn_consent_stops_the_planned_post(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    from app.social.assets import revoke_consent

    draft = _ready(session, raw_dir, shows_persons=True, consent_confirmed=True)
    start_autopost(session, CONFIG, draft, "demo", WHEN)

    revoke_consent(session, _asset_of(session, draft), "demo")

    assert provider.deleted == ["r1"]
    assert draft.status is PostStatus.IN_REVIEW
    assert _latest(session, draft).status is PublicationStatus.CANCELED


def test_withdrawn_consent_is_retried_until_the_service_answers(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    from app.social.assets import revoke_consent

    draft = _ready(session, raw_dir, shows_persons=True, consent_confirmed=True)
    start_autopost(session, CONFIG, draft, "demo", WHEN)
    provider.fetch_error = PublishingError("nicht erreichbar.")

    revoke_consent(session, _asset_of(session, draft), "demo")
    assert _latest(session, draft).delete_pending

    provider.fetch_error = None
    sync_publications(session)
    assert provider.deleted == ["r1"]
    assert not _latest(session, draft).delete_pending


def test_deleting_removes_the_copy_at_the_service(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)
    start_autopost(session, CONFIG, draft, "demo")
    provider.set("r1", RemoteStatus.PUBLISHED)
    sync_publications(session)

    provider.delete_error = PublishingError("nicht erreichbar.")
    with pytest.raises(PublicationError, match="Nicht gelöscht"):
        delete_briefing(session, draft.briefing_id, "demo")
    assert session.get(Briefing, draft.briefing_id) is not None
    summary = purge_expired(session, now=utcnow() + timedelta(days=200), days=90)
    assert summary.deleted_briefing_ids == []

    provider.delete_error = None
    summary = purge_expired(session, now=utcnow() + timedelta(days=200), days=90)
    assert len(summary.deleted_briefing_ids) == 1
    assert provider.deleted == ["r1"]
    assert session.exec(select(Publication)).all() == []


# --- pages ---


def _fake(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLISHING_PROVIDER", "fake")


def test_page_offers_three_ways(
    social_client: TestClient, session: Session, raw_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    draft = _ready(session, raw_dir)
    url = f"/social/briefings/{draft.briefing_id}"
    before = social_client.get(url).text
    assert "Jetzt posten" not in before and "Text kopieren" in before

    _fake(monkeypatch)
    page = social_client.get(url).text
    for text in ("Jetzt posten", "Posten planen", "Selbst posten", "Text kopieren", "Testbetrieb"):
        assert text in page


def test_post_now_in_the_ui(
    social_client: TestClient, session: Session, raw_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake(monkeypatch)
    draft = _ready(session, raw_dir)
    page = social_client.post(
        f"/social/drafts/{draft.id}/autopost", data={"mode": "now"}, follow_redirects=True
    ).text
    assert "Wird gepostet" in page and "Text kopieren" not in page

    fragment = social_client.get(f"/social/drafts/{draft.id}/publication")
    assert "hx-get" in fragment.text and "hx-refresh" not in fragment.headers
    sync_publications(session)
    fragment = social_client.get(f"/social/drafts/{draft.id}/publication")
    assert fragment.headers["hx-refresh"] == "true"
    page = social_client.get(f"/social/briefings/{draft.briefing_id}").text
    assert "Automatisch gepostet" in page and "Jetzt posten" not in page


@pytest.mark.parametrize("data", [{}, {"mode": "scheduled"}, {"mode": "quatsch", "day": "x"}])
def test_incomplete_form_never_posts(
    social_client: TestClient,
    session: Session,
    raw_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    data: dict[str, str],
) -> None:
    _fake(monkeypatch)
    draft = _ready(session, raw_dir)
    assert social_client.post(f"/social/drafts/{draft.id}/autopost", data=data).status_code == 422
    assert latest_publication(session, draft.id or 0) is None


def test_plan_move_and_stop_in_the_ui(
    social_client: TestClient, session: Session, raw_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _fake(monkeypatch)
    draft = _ready(session, raw_dir)
    calendar = "/social/calendar?view=week&date=2099-01-12"
    unplanned = social_client.get(calendar).text
    assert "Automatisch posten" in unplanned and "Nur Termin" in unplanned

    plan = {"mode": "scheduled", "day": "2099-01-12", "time": "10:30", "back": calendar}
    response = social_client.post(f"/social/drafts/{draft.id}/autopost", data=plan)
    assert "postet automatisch" in response.text
    assert f'action="/social/drafts/{draft.id}/autopost"' in response.text  # moving stays automatic
    page = social_client.get(f"/social/briefings/{draft.briefing_id}").text
    assert "12.01.2099 10:30" in page and "Freigabe zurückziehen" not in page

    assert social_client.post(f"/social/briefings/{draft.briefing_id}/delete").status_code == 409
    page = social_client.post(f"/social/drafts/{draft.id}/autopost/stop").text
    session.refresh(draft)
    assert draft.status is PostStatus.APPROVED and draft.scheduled_at is None
    assert "Automatisches Posten gestoppt" in page and "Jetzt posten" in page


def test_unclear_order_in_the_ui(
    social_client: TestClient, session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _unclear(session, raw_dir, provider)
    page = social_client.get(f"/social/briefings/{draft.briefing_id}").text
    assert "Unklar, ob der Beitrag online geht" in page and "Erneut senden" in page
    page = social_client.post(
        f"/social/drafts/{draft.id}/autopost/resolve", data={"posted": "0"}
    ).text
    assert "Jetzt posten" in page


def test_direct_posting_needs_login_and_csrf(
    client: TestClient, session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    draft = _ready(session, raw_dir)
    del client.headers["X-CSRF-Token"]
    url = f"/social/drafts/{draft.id}/autopost"
    assert client.post(url, data={"mode": "now"}).status_code == 403
    client.cookies.clear()
    client.post(url, data={"mode": "now"}, follow_redirects=False)
    assert provider.requests == []


# --- Postproxy client ---

Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture
def postproxy_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PUBLISHING_PROVIDER", "postproxy")
    monkeypatch.setenv("POSTPROXY_API_KEY", "test-schluessel")
    monkeypatch.setenv("POSTPROXY_INSTAGRAM_PROFILE_ID", "ig1")
    monkeypatch.setenv("POSTPROXY_FACEBOOK_PROFILE_ID", "fb1")
    monkeypatch.setenv("POSTPROXY_FACEBOOK_PAGE_ID", "page1")


def _postproxy(handler: Handler) -> PostproxyProvider:
    return PostproxyProvider(httpx.MockTransport(handler))


def _answer(
    status: str = "processing", platform: dict[str, object] | None = None, **values: object
) -> httpx.Response:
    platforms = [{"platform": "instagram", "status": "processing", **(platform or {})}]
    return httpx.Response(
        200, json={"id": "p1", "status": status, "platforms": platforms, **values}
    )


@pytest.mark.usefixtures("postproxy_env")
def test_postproxy_request() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        request.read()
        seen.append(request)
        return _answer("pending", scheduled_at="2099-01-12T09:30:00Z")

    remote = _postproxy(handler).publish(
        PublishRequest(
            Channel.FACEBOOK, "Hallo", [b"eins", b"zwei"], WHEN_UTC, True, idempotency_key="k1"
        )
    )

    assert remote == RemotePost("p1", RemoteStatus.SCHEDULED)
    (request,) = seen
    assert str(request.url) == "https://api.postproxy.dev/api/posts"
    assert request.headers["authorization"] == "Bearer test-schluessel"
    assert request.headers["idempotency-key"] == "k1"
    body = request.content.decode()
    for name, value in {
        "post[body]": "Hallo",
        "profiles[]": "fb1",
        "platforms[facebook][format]": "post",
        "platforms[facebook][page_id]": "page1",
        "platforms[facebook][made_with_ai]": "true",
        "post[scheduled_at]": "2099-01-12T09:30:00+00:00",
    }.items():
        assert f'name="{name}"\r\n\r\n{value}\r\n' in body
    assert body.count('name="media[]"') == 2
    assert body.index("eins") < body.index("zwei")


@pytest.mark.usefixtures("postproxy_env")
def test_postproxy_story_and_text_only() -> None:
    bodies: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        bodies.append(httpx.QueryParams(request.read().decode(errors="replace")).__str__())
        return _answer()

    client = _postproxy(handler)
    client.publish(PublishRequest(Channel.INSTAGRAM_STORY, "", [], idempotency_key="k"))
    client.publish(PublishRequest(Channel.FACEBOOK, "Text", [], idempotency_key="k"))
    assert "story" in bodies[0] and "scheduled_at" not in bodies[0]
    assert "page1" in bodies[1] and "made_with_ai" not in bodies[1]


@pytest.mark.usefixtures("postproxy_env")
@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (_answer("processed"), RemotePost("p1", RemoteStatus.PROCESSING)),
        (
            _answer("processed", {"status": "failed_waiting_for_retry"}),
            RemotePost("p1", RemoteStatus.PROCESSING),
        ),
        (
            _answer("processed", {"status": "published", "permalink": "https://x.example/1"}),
            RemotePost("p1", RemoteStatus.PUBLISHED, permalink="https://x.example/1"),
        ),
        (
            _answer("processed", {"status": "published", "permalink": "javascript:alert(1)"}),
            RemotePost("p1", RemoteStatus.PUBLISHED),
        ),
        (
            _answer(
                "processed",
                {"status": "failed", "error": "a", "error_details": {"postproxy_note": "b"}},
            ),
            RemotePost("p1", RemoteStatus.FAILED, error="b"),
        ),
        (
            _answer("media_processing_failed", media=[{"status": "failed", "error_message": "m"}]),
            RemotePost("p1", RemoteStatus.FAILED, error="m"),
        ),
    ],
)
def test_postproxy_states(response: httpx.Response, expected: RemotePost) -> None:
    assert _postproxy(lambda _: response).fetch("p1") == expected


@pytest.mark.usefixtures("postproxy_env")
def test_postproxy_lost_answer_is_repeated_with_the_same_key() -> None:
    keys: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        keys.append(request.headers["idempotency-key"])
        if len(keys) == 1:
            raise httpx.ReadTimeout("", request=request)
        return _answer()

    remote = _postproxy(handler).publish(
        PublishRequest(Channel.FACEBOOK, "Text", idempotency_key="k9")
    )
    assert remote.remote_id == "p1" and keys == ["k9", "k9"]


def _raise(error: type[httpx.TransportError]) -> Handler:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error("", request=request)

    return handler


@pytest.mark.usefixtures("postproxy_env")
@pytest.mark.parametrize(
    ("handler", "unclear"),
    [
        (_raise(httpx.ConnectError), False),
        (_raise(httpx.ReadTimeout), True),
        (lambda _: httpx.Response(503), True),
        (lambda _: httpx.Response(200, text="<html>"), True),
        (lambda _: httpx.Response(401, json={"error": "Invalid"}), False),
        (lambda _: httpx.Response(422, json={"errors": ["Media fehlt"]}), False),
        (lambda _: httpx.Response(429, json={"message": "limit"}), False),
    ],
)
def test_postproxy_errors(handler: Handler, unclear: bool) -> None:
    request = PublishRequest(Channel.FACEBOOK, "Text", idempotency_key="k")
    with pytest.raises(PublishingError) as caught:
        _postproxy(handler).publish(request)
    assert isinstance(caught.value, PublishingUnclearError) is unclear
    assert "test-schluessel" not in str(caught.value)


@pytest.mark.usefixtures("postproxy_env")
def test_postproxy_delete() -> None:
    _postproxy(lambda _: httpx.Response(404)).delete("p1")  # already gone
    with pytest.raises(PublishingError):
        _postproxy(lambda _: httpx.Response(500)).delete("p1")


@pytest.mark.usefixtures("postproxy_env")
def test_postproxy_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    assert publishing_problems(production=True) == []
    provider = get_publishing_provider()
    assert provider is not None and provider.supports(Channel.FACEBOOK)
    assert not provider.supports(Channel.LINKEDIN)

    monkeypatch.delenv("POSTPROXY_FACEBOOK_PAGE_ID")
    assert not provider.supports(Channel.FACEBOOK)
    assert "POSTPROXY_FACEBOOK_PAGE_ID" in publishing_problems()[0]
    monkeypatch.delenv("POSTPROXY_API_KEY")
    assert get_publishing_provider() is None
    with pytest.raises(ProviderConfigError):
        PostproxyProvider()


def test_fake_is_refused_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    assert publishing_problems(production=True) == []  # off
    _fake(monkeypatch)
    assert publishing_problems() == []
    assert "fake" in publishing_problems(production=True)[0]


def test_sync_thread_runs_only_when_configured(
    session: Session, monkeypatch: pytest.MonkeyPatch, raw_dir: Path
) -> None:
    import time

    engine = session.get_bind()
    assert start_publication_sync(engine) is None  # type: ignore[arg-type]
    _fake(monkeypatch)
    draft = _ready(session, raw_dir)
    start_autopost(session, CONFIG, draft, "demo")
    sync = PublicationSync(engine, seconds=0.02)  # type: ignore[arg-type]
    sync.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline and draft.status is not PostStatus.PUBLISHED:
        time.sleep(0.02)
        session.refresh(draft)
    sync.stop()
    assert draft.status is PostStatus.PUBLISHED


def test_campaign_with_a_planned_post_is_not_half_deleted(
    session: Session, raw_dir: Path, provider: RecordingProvider
) -> None:
    from app.social.models import Campaign

    campaign = Campaign(
        name="Demo", brand_key="demo", area="kurse", occasion_type="kurs",
        event_date=WHEN.date(), created_by="demo",
    )  # fmt: skip
    session.add(campaign)
    session.commit()
    first, second = _ready(session, raw_dir), _ready(session, raw_dir)
    for draft in (first, second):
        briefing = session.get(Briefing, draft.briefing_id)
        assert briefing is not None
        briefing.campaign_id = campaign.id
        session.add(briefing)
    session.commit()
    start_autopost(session, CONFIG, second, "demo", WHEN)

    with pytest.raises(PublicationError):
        delete_campaign(session, campaign.id or 0, "demo")
    assert session.get(PostDraft, first.id) is not None
