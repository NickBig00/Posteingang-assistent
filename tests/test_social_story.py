"""Stories: only the image, no text below it (docs/ENTSCHEIDUNGEN.md 8.12)."""

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.llm.fake import FakeProvider
from app.core.outcomes import Outcome
from app.main import app
from app.social.briefing_image import set_briefing_image
from app.social.briefings import create_briefing
from app.social.calendar import CalendarError, export_text
from app.social.drafts import generate_drafts
from app.social.flow import draft_flow
from app.social.infographic import suggest_texts
from app.social.llm.client import SocialLLMClient
from app.social.models import (
    Channel,
    CheckResult,
    ImageSource,
    InfoGraphic,
    PostDraft,
    PostStatus,
)
from app.social.review import (
    ReviewNotAllowedError,
    approval_blockers,
    approve_draft,
    edit_draft,
    recheck_draft,
    reject_draft,
    reopen_draft,
)
from app.social.revisions import RevisionError, revise_post
from app.social.web import get_social_client, get_social_config
from tests.social_helpers import course_input, demo_config, scripted

CONFIG = demo_config()
CLIENT = SocialLLMClient(scripted())
OLD_TEXT = "Alter Story-Text aus der Zeit vor der Umstellung"


@pytest.fixture
def web(client: TestClient) -> Iterator[TestClient]:
    app.dependency_overrides[get_social_config] = lambda: CONFIG
    app.dependency_overrides[get_social_client] = lambda: CLIENT
    yield client


def _story(session: Session) -> PostDraft:
    briefing = create_briefing(
        session, CONFIG, course_input(channels=[Channel.INSTAGRAM_STORY]), "demo"
    )
    return generate_drafts(session, CONFIG, CLIENT, briefing)[0]


def _with_image(session: Session, draft: PostDraft) -> None:
    set_briefing_image(session, draft.briefing_id, ImageSource.COLOR, None, "demo")
    session.add(InfoGraphic(briefing_id=draft.briefing_id, headline="Rücken-Fit"))
    session.commit()


def _old_story(session: Session) -> PostDraft:
    """A story from before the change: with text, hashtags and a failed length check."""
    draft = _story(session)
    draft.text, draft.hashtags, draft.is_ai_suggestion = OLD_TEXT, ["#Kurse"], True
    draft.status = PostStatus.NEEDS_MANUAL_REVIEW
    session.add(draft)
    session.add(
        CheckResult(
            draft_id=draft.id or 0,
            check_key="laenge",
            outcome=Outcome.ERROR,
            reason="299 Zeichen",
        )
    )
    session.commit()
    return draft


def test_story_needs_an_image_for_the_approval(session: Session) -> None:
    draft = _story(session)

    assert approval_blockers(session, draft, CONFIG) == ["Eine Story braucht ein Bild."]
    (entry,) = draft_flow(session, CONFIG, draft, {}).checklist
    assert (entry.label, entry.optional) == ("Bild wählen", False)
    with pytest.raises(ReviewNotAllowedError, match="braucht ein Bild"):
        approve_draft(session, draft, "demo", CONFIG)


def test_story_with_text_on_the_image_is_approved(session: Session) -> None:
    draft = _story(session)
    _with_image(session, draft)

    approve_draft(session, draft, "demo", CONFIG)

    assert draft.status is PostStatus.APPROVED


def test_story_text_can_be_neither_edited_nor_revised(session: Session) -> None:
    draft = _story(session)

    with pytest.raises(ReviewNotAllowedError, match="keinen Beitragstext"):
        edit_draft(session, CONFIG, CLIENT, draft, "Text", "", "demo")
    with pytest.raises(RevisionError, match="keinen Beitragstext"):
        revise_post(session, CONFIG, CLIENT, draft, "Kürzer", "demo")
    assert draft.text == ""


def test_rejected_story_can_be_reopened(session: Session) -> None:
    draft = _story(session)
    reject_draft(session, draft, "demo")

    reopen_draft(session, CONFIG, CLIENT, draft, "demo")

    assert draft.status is PostStatus.IN_REVIEW


def test_older_story_hides_its_text_and_its_text_checks(web: TestClient, session: Session) -> None:
    draft = _old_story(session)
    _with_image(session, draft)

    assert draft.full_text == ""
    page = web.get(f"/social/briefings/{draft.briefing_id}").text
    assert OLD_TEXT not in page
    assert "299 Zeichen" not in page
    assert "Fehler" not in web.get("/social").text

    recheck_draft(session, CONFIG, CLIENT, draft, "demo")

    assert draft.status is PostStatus.IN_REVIEW
    assert approval_blockers(session, draft, CONFIG) == []
    assert draft.text == OLD_TEXT  # stored content is not deleted


def test_page_and_publishing_offer_no_text(web: TestClient, session: Session) -> None:
    draft = _story(session)
    _with_image(session, draft)
    url = f"/social/briefings/{draft.briefing_id}"

    page = web.get(url).text
    assert "data-story-note" in page
    assert f"/social/drafts/{draft.id}/edit" not in page
    assert "Text: KI-Vorschlag" not in page

    approve_draft(session, draft, "demo", CONFIG)
    page = web.get(url).text
    assert "Text kopieren" not in page
    assert f"/social/drafts/{draft.id}/image.jpg" in page
    assert web.get(f"/social/drafts/{draft.id}/export").status_code == 409
    with pytest.raises(CalendarError, match="keinen Beitragstext"):
        export_text(draft)


def test_other_channels_keep_text_and_copy_button(web: TestClient, session: Session) -> None:
    briefing = create_briefing(
        session,
        CONFIG,
        course_input(channels=[Channel.INSTAGRAM_STORY, Channel.FACEBOOK]),
        "demo",
    )
    story, facebook = generate_drafts(session, CONFIG, CLIENT, briefing)

    page = web.get(f"/social/briefings/{briefing.id}").text

    assert f"/social/drafts/{facebook.id}/edit" in page
    assert f"/social/drafts/{story.id}/edit" not in page
    approve_draft(session, facebook, "demo", CONFIG)
    assert "Text kopieren" in web.get(f"/social/briefings/{briefing.id}").text


def test_text_suggestion_for_the_image_uses_the_first_draft_with_text(session: Session) -> None:
    briefing = create_briefing(
        session,
        CONFIG,
        course_input(channels=[Channel.INSTAGRAM_STORY, Channel.FACEBOOK]),
        "demo",
    )
    provider = FakeProvider()
    client = SocialLLMClient(provider)
    generate_drafts(session, CONFIG, client, briefing)

    suggest_texts(session, CONFIG, client, briefing, "demo")

    user = next(u for task, _, u in provider.calls if task == "graphic_text")
    assert "freuen uns auf dich" in user
    assert session.exec(select(InfoGraphic)).one().headline
