"""Different posts instead of the same company facts (ENTSCHEIDUNGEN 8.14). Fake provider only."""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from sqlmodel import Session

from app.core.llm.fake import FakeProvider
from app.core.members import Member
from app.core.profiles import ProfileError
from app.social.briefings import create_briefing
from app.social.checking import member_names
from app.social.drafts import generate_drafts
from app.social.llm.client import SocialLLMClient
from app.social.models import Briefing, Channel, PostDraft, PostStatus
from app.social.profiles import DEFAULT_BRAND_PROFILES_DIR, BackgroundFact, load_brand_profile
from app.social.variety import (
    ANGLES,
    MAX_BACKGROUND_FACTS,
    MAX_OPENING_LENGTH,
    MAX_OPENINGS,
    DraftVariety,
    draft_variety,
    is_used,
    opening,
    select_background,
)
from tests.social_helpers import course_input, demo_config

CONFIG = demo_config()
MATS = "Matten und Kleingeräte liegen im Kursraum bereit."


def _briefing(session: Session, **overrides: object) -> Briefing:
    return create_briefing(session, CONFIG, course_input(**overrides), "demo")


def _post(session: Session, text: str, **overrides: object) -> PostDraft:
    status = overrides.pop("status", PostStatus.IN_REVIEW)
    channel = overrides.pop("channel", Channel.FACEBOOK)
    briefing = _briefing(session, **overrides)
    draft = PostDraft(briefing_id=briefing.id, channel=channel, text=text, status=status)
    session.add(draft)
    session.commit()
    return draft


def _variety(session: Session) -> DraftVariety:
    return draft_variety(session, CONFIG, _briefing(session), member_names(session))


def _facts(*texts: str) -> list[BackgroundFact]:
    return [BackgroundFact(text=t) for t in texts]


# --- profile ---


def _load(tmp_path: Path, facts: list[dict[str, object]]) -> None:
    data = yaml.safe_load((DEFAULT_BRAND_PROFILES_DIR / "demo.yaml").read_text(encoding="utf-8"))
    path = tmp_path / "brand.yaml"
    path.write_text(
        yaml.safe_dump(data | {"background_facts": facts}, allow_unicode=True), encoding="utf-8"
    )
    load_brand_profile(path)


def test_background_facts_are_optional_and_accept_plain_numbers(tmp_path: Path) -> None:
    _load(tmp_path, [])
    _load(tmp_path, [{"text": "Der Zirkel hat sieben Geräte auf 300 m².", "areas": ["fitness"]}])


@pytest.mark.parametrize(
    "fact",
    [
        {"text": "Der Kurs startet am 03.11.2026."},
        {"text": "Geöffnet ab 8:00 Uhr."},
        {"text": "Die Karte kostet 19,00 €."},
        {"text": "Anruf genügt: 01234 567890."},
        {"text": "Schöner Raum", "areas": ["sauna"]},
        {"text": ""},
    ],
    ids=["date", "time", "price", "phone", "unknown-area", "empty"],
)
def test_facts_that_belong_into_the_briefing_are_rejected(
    tmp_path: Path, fact: dict[str, object]
) -> None:
    with pytest.raises(ProfileError):
        _load(tmp_path, [fact])


# --- selection ---


def test_used_fact_is_recognised_in_other_words() -> None:
    assert is_used(MATS, "Bring nichts mit: Matten und Kleingeräte sind im Kursraum für dich da.")
    assert not is_used(MATS, "Neuer Kurs am Dienstag, melde dich an.")


def test_matching_fact_comes_first_and_the_number_is_limited() -> None:
    facts = _facts("Alpha Saunabereich", "Beta Ernährung", "Gamma Parkplatz", "Rückenschule")

    chosen = select_background(facts, area="fitness", topic="Neuer Rückenkurs", recent=[], turn=0)

    assert chosen[0] == "Rückenschule"
    assert len(chosen) == MAX_BACKGROUND_FACTS


def test_facts_rotate_and_recently_used_ones_are_left_out() -> None:
    facts = _facts("Saunabereich", "Ernährung", "Parkplatz", "Gymnastikraum")

    def pick(turn: int, recent: list[str]) -> list[str]:
        return select_background(facts, area="fitness", topic="", recent=recent, turn=turn)

    assert pick(0, [])[0] != pick(1, [])[0]
    assert "Saunabereich" not in pick(0, ["Unser Saunabereich ist offen."])
    assert pick(0, [f.text for f in facts]) == []


def test_only_facts_of_the_area() -> None:
    facts = [BackgroundFact(text="Kursraum", areas=["kurse"]), BackgroundFact(text="Eingang")]

    assert select_background(facts, area="fitness", topic="", recent=[], turn=0) == ["Eingang"]


def test_opening_is_the_first_sentence_and_short() -> None:
    assert opening("Lust auf Bewegung? Dann komm vorbei.") == "Lust auf Bewegung?"
    assert opening("Neuer Kurs\nab Dienstag") == "Neuer Kurs"
    assert len(opening("Wort " * 100)) <= MAX_OPENING_LENGTH + 2


# --- recent posts ---


def test_openings_of_recent_posts_of_the_same_area_only(session: Session) -> None:
    _post(session, "Lust auf Bewegung? Komm vorbei.")
    _post(session, "Sie möchten starten? Gern.", area="physio")
    _post(session, "Verworfen! Weg damit.", status=PostStatus.REJECTED)
    _post(session, "Alter Story-Text. Weg.", channel=Channel.INSTAGRAM_STORY)

    variety = _variety(session)

    assert variety.recent_openings == ["Lust auf Bewegung?"]


def test_openings_are_limited_newest_first(session: Session) -> None:
    for number in range(MAX_OPENINGS + 2):
        _post(session, f"Satz {number}. Mehr.")

    openings = _variety(session).recent_openings

    assert len(openings) == MAX_OPENINGS
    assert openings[0] == f"Satz {MAX_OPENINGS + 1}."


def test_openings_with_persons_are_never_sent(session: Session) -> None:
    session.add(
        Member(
            member_number="M-1",
            name="Erika Beispiel",
            email="erika@fitness.example",
            contract_start=date(2026, 1, 1),
            minimum_term_months=12,
            notice_period_months=1,
            renewal_period_months=1,
            monthly_fee_eur=Decimal("29.00"),
        )
    )
    session.commit()
    _post(session, "Erika Beispiel trainiert wieder! Toll.")
    _post(session, "Trainerin Demo zeigt es. Komm vorbei.")

    assert _variety(session).recent_openings == []


# --- prompt ---


def test_consecutive_posts_get_different_prompts(session: Session) -> None:
    provider = FakeProvider()
    client = SocialLLMClient(provider)
    briefings = [_briefing(session, channels=[Channel.FACEBOOK]) for _ in range(2)]
    for briefing in briefings:
        generate_drafts(session, CONFIG, client, briefing)

    first, second = [(s, u) for task, s, u in provider.calls if task == "post_draft"]
    angles = [next(a for a in ANGLES if a in system) for system, _ in (first, second)]
    assert angles[0] != angles[1]
    assert "<letzte_beitraege>" not in first[1]
    assert "<letzte_beitraege>" in second[1]


def test_description_is_background_only(session: Session) -> None:
    provider = FakeProvider()
    briefing = _briefing(session, channels=[Channel.FACEBOOK])

    generate_drafts(session, CONFIG, SocialLLMClient(provider), briefing)

    _, system, user = provider.calls[0]
    assert CONFIG.brand.description not in system
    assert f"<betrieb>{CONFIG.brand.description}</betrieb>" in user
    assert MATS in user
    # The source is for people only.
    assert "gesundheitszentrum.example" not in system + user
