"""Several calls to action per area, chosen per post (ENTSCHEIDUNGEN 8.2). Fake provider only."""

from collections.abc import Iterator
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.llm.fake import FakeProvider
from app.core.profiles import ProfileError
from app.main import app
from app.social.briefings import BriefingFormError, create_briefing, parse_briefing_form
from app.social.drafts import generate_drafts
from app.social.llm.client import SocialLLMClient
from app.social.models import Briefing, Channel, PostDraft
from app.social.profiles import DEFAULT_BRAND_PROFILES_DIR, BrandProfile, load_brand_profile
from app.social.web import get_social_client, get_social_config
from tests.social_helpers import course_input, demo_config

CONFIG = demo_config()
DEMO_BRAND = DEFAULT_BRAND_PROFILES_DIR / "demo.yaml"
FIRST = "14 Tage kostenlos probetrainieren"
SECOND = "Schau vorbei und lerne unser Trainingsteam kennen"


def _form(**overrides: str) -> dict[str, str]:
    return {
        "area": "fitness",
        "occasion_type": "team",
        "notes": "Neue Geräte auf der Trainingsfläche",
    } | overrides


def _load(tmp_path: Path, **changes: object) -> BrandProfile:
    data = yaml.safe_load(DEMO_BRAND.read_text(encoding="utf-8")) | changes
    path = tmp_path / "brand.yaml"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return load_brand_profile(path)


# --- profile ---


def test_area_lists_several_calls_to_action_and_the_first_is_the_default() -> None:
    brand = CONFIG.brand

    assert brand.calls_to_action("fitness") == [FIRST, SECOND]
    assert brand.call_to_action_for("fitness") == FIRST
    assert brand.call_to_action_for("fitness", SECOND) == SECOND


def test_a_single_text_still_works_for_brand_and_area() -> None:
    brand = CONFIG.brand

    # `call_to_action: <Text>` as before: a list with one entry.
    assert brand.call_to_action == [FIRST]
    assert brand.calls_to_action("kurse") == [FIRST]
    assert brand.calls_to_action("firmenfitness") == [
        "Jetzt ein unverbindliches Angebot für Ihr Unternehmen anfragen"
    ]


def test_brand_level_list_is_accepted(tmp_path: Path) -> None:
    brand = _load(tmp_path, call_to_action=["Jetzt anfragen", "Wir beraten gern"])

    assert brand.calls_to_action("kurse") == ["Jetzt anfragen", "Wir beraten gern"]


@pytest.mark.parametrize(
    "value",
    [[], ["Jetzt anfragen", "Jetzt anfragen"], ["  "], [f"Option {n}" for n in range(6)]],
    ids=["empty", "duplicate", "blank", "too-many"],
)
def test_invalid_lists_are_rejected(tmp_path: Path, value: list[str]) -> None:
    with pytest.raises(ProfileError):
        _load(tmp_path, call_to_action=value)


# --- form and drafts ---


def test_form_takes_the_chosen_call_to_action() -> None:
    data = parse_briefing_form(_form(call_to_action=SECOND), ["instagram_post"], CONFIG)

    assert data.call_to_action == SECOND


def test_form_without_choice_uses_the_default() -> None:
    data = parse_briefing_form(_form(), ["instagram_post"], CONFIG)

    assert data.call_to_action == FIRST


def test_form_rejects_a_text_that_is_not_in_the_area() -> None:
    with pytest.raises(BriefingFormError) as excinfo:
        parse_briefing_form(_form(call_to_action="Frei erfunden"), ["instagram_post"], CONFIG)

    assert "call_to_action" in excinfo.value.errors


def test_draft_prompt_uses_the_chosen_call_to_action(session: Session) -> None:
    data = course_input(area="fitness", channels=[Channel.FACEBOOK], call_to_action=SECOND)
    briefing = create_briefing(session, CONFIG, data, "demo")
    generate_drafts(session, CONFIG, SocialLLMClient(FakeProvider()), briefing)

    draft = session.exec(select(PostDraft)).one()
    assert SECOND in draft.text and FIRST not in draft.text


def test_old_briefings_without_choice_use_the_default(session: Session) -> None:
    briefing = create_briefing(session, CONFIG, course_input(channels=[Channel.FACEBOOK]), "demo")
    assert briefing.call_to_action is None
    generate_drafts(session, CONFIG, SocialLLMClient(FakeProvider()), briefing)

    assert FIRST in session.exec(select(PostDraft)).one().text


# --- web ---


@pytest.fixture
def social_client(client: TestClient) -> Iterator[TestClient]:
    app.dependency_overrides[get_social_client] = lambda: SocialLLMClient(FakeProvider())
    app.dependency_overrides[get_social_config] = demo_config
    yield client


def test_form_offers_a_choice_only_where_there_is_one(social_client: TestClient) -> None:
    fitness = social_client.get("/social/briefings/form?area=fitness&occasion_type=team")
    kurse = social_client.get("/social/briefings/form?area=kurse&occasion_type=team")

    assert '<select name="call_to_action"' in fitness.text
    assert f'<option value="{SECOND}"' in fitness.text
    assert '<select name="call_to_action"' not in kurse.text
    assert f"Handlungsaufforderung: {FIRST}" in kurse.text


def test_changing_the_area_drops_a_choice_of_the_other_area(social_client: TestClient) -> None:
    html = social_client.get(
        "/social/briefings/form",
        params={"area": "kurse", "occasion_type": "team", "call_to_action": SECOND},
    ).text

    assert f'name="call_to_action" value="{FIRST}"' in html


def test_submit_stores_the_choice_and_shows_it(social_client: TestClient, session: Session) -> None:
    response = social_client.post(
        "/social/briefings",
        data=_form(call_to_action=SECOND) | {"channels": ["facebook"]},
        follow_redirects=False,
    )

    assert response.status_code == 303
    assert session.exec(select(Briefing)).one().call_to_action == SECOND
    detail = social_client.get(response.headers["location"]).text
    assert f"<dt>Handlungsaufforderung</dt><dd>{SECOND}</dd>" in detail
