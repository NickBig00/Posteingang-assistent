"""M19: overview with category (AI) and relevance (hard urgency by deterministic code)."""

import json
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.core.llm.fake import FakeProvider
from app.core.profiles import PROFILES_DIR
from app.inbox.evaluation import evaluate, render_markdown
from app.inbox.llm.client import LLMClient
from app.inbox.models import Classification, InboxItem, ItemSource, ItemStatus
from app.inbox.pipeline import process_item
from app.inbox.profiles import Profile, load_profile
from app.inbox.relevance import (
    Relevance,
    assess,
    find_deadlines,
    hard_urgency,
    in_advertising_view,
    is_dunning,
    local_date,
)
from app.inbox.web import get_today
from app.main import app
from tests.conftest import SAMPLES_DIR

CASES = json.loads(
    (Path(__file__).parent.parent / "samples" / "relevance" / "cases.json").read_text("utf-8")
)["items"]
DAY = date(2026, 12, 1)


@pytest.fixture(scope="module")
def profile() -> Profile:
    return load_profile(PROFILES_DIR / "fitness.yaml")


# --- deterministic urgency against the labelled synthetic set ---


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_hard_urgency_matches_the_labelled_set(case: dict) -> None:
    received = date.fromisoformat(case["received"])
    today = date.fromisoformat(case["today"])

    hard = hard_urgency(case["text"], received, today, case.get("urgent_keywords", []))
    deadlines = find_deadlines(case["text"], received)

    assert (hard.relevance.value if hard else None) == case["expected_hard"]
    assert (deadlines[0].isoformat() if deadlines else None) == case["expected_deadline"]


def test_labelled_set_covers_every_hard_level() -> None:
    assert {c["expected_hard"] for c in CASES} == {"heute", "woche", None}
    assert all(c["id"] and c["text"] for c in CASES)


def test_relative_deadline_counts_from_receipt_and_moves_with_today() -> None:
    text = "Zahlbar innerhalb von 14 Tagen."

    assert find_deadlines(text, DAY) == [date(2026, 12, 15)]
    assert hard_urgency(text, DAY, date(2026, 12, 7)) is None
    week = hard_urgency(text, DAY, date(2026, 12, 8))
    assert week is not None and week.relevance == Relevance.WEEK
    today = hard_urgency(text, DAY, date(2026, 12, 14))
    assert today is not None and today.relevance == Relevance.TODAY
    assert today.reason == "Frist am 15.12.2026"


def test_dunning_wins_over_deadlines() -> None:
    hard = hard_urgency("2. Mahnung, zahlbar bis 20.12.2026", DAY, DAY)

    assert hard is not None and hard.relevance == Relevance.TODAY
    assert "Mahnung" in hard.reason
    assert is_dunning("ZAHLUNGSERINNERUNG")
    assert not is_dunning("Wir mahnen zur Vorsicht beim Training.")


# --- combination with the AI's category and tone ---


@pytest.mark.parametrize(
    ("tone", "expected"),
    [
        ("dringlich", Relevance.WEEK),
        ("anliegen", Relevance.WEEK),
        ("info", Relevance.INFO),
        ("werbung", Relevance.UNIMPORTANT),
    ],
)
def test_tone_maps_to_relevance_without_hard_signal(
    profile: Profile, tone: str, expected: Relevance
) -> None:
    result = assess(
        text="Hallo",
        received_on=DAY,
        today=DAY,
        status=ItemStatus.PROCESSED,
        category=profile.category("mitglieder"),
        tone=tone,
    )

    assert result is not None and result.relevance == expected
    assert result.by_code is False


def test_ai_never_reaches_today_and_never_lowers_a_hard_signal(profile: Profile) -> None:
    urgent_ai = assess(
        text="Bitte SOFORT antworten!",
        received_on=DAY,
        today=DAY,
        status=ItemStatus.PROCESSED,
        category=profile.category("mitglieder"),
        tone="dringlich",
    )
    dunning_as_ad = assess(
        text="Letzte Mahnung",
        received_on=DAY,
        today=DAY,
        status=ItemStatus.PROCESSED,
        category=profile.category("werbung_newsletter"),
        tone="werbung",
    )
    deadline_as_info = assess(
        text="Frist bis 05.12.2026",
        received_on=DAY,
        today=DAY,
        status=ItemStatus.PROCESSED,
        category=profile.category("sonstiges"),
        tone="info",
    )

    assert urgent_ai is not None and urgent_ai.relevance == Relevance.WEEK
    assert dunning_as_ad is not None and dunning_as_ad.relevance == Relevance.TODAY
    assert dunning_as_ad.by_code
    assert deadline_as_info is not None and deadline_as_info.relevance == Relevance.WEEK
    assert deadline_as_info.by_code and deadline_as_info.reason == "Frist am 05.12.2026"


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (ItemStatus.NEEDS_MANUAL_REVIEW, "manuelle Prüfung nötig"),
        (ItemStatus.NEW, "noch nicht verarbeitet"),
    ],
)
def test_items_waiting_for_a_human_are_at_least_this_week(
    profile: Profile, status: ItemStatus, reason: str
) -> None:
    result = assess(
        text="Newsletter",
        received_on=DAY,
        today=DAY,
        status=status,
        category=profile.category("werbung_newsletter"),
        tone="werbung",
    )

    assert result is not None and result.relevance == Relevance.WEEK
    assert result.reason == reason and result.by_code
    assert not in_advertising_view(profile.category("werbung_newsletter"), result)


def test_processed_item_without_categorisation_is_this_week() -> None:
    result = assess(
        text="x", received_on=DAY, today=DAY, status=ItemStatus.PROCESSED, category=None, tone=None
    )

    assert result is not None and result.relevance == Relevance.WEEK
    assert result.reason == "nicht eingestuft"


@pytest.mark.parametrize("status", [ItemStatus.DONE, ItemStatus.REJECTED])
def test_finished_items_have_no_relevance(status: ItemStatus) -> None:
    assert (
        assess(text="Mahnung", received_on=DAY, today=DAY, status=status, category=None, tone=None)
        is None
    )


def test_profile_keywords_are_hard_urgency() -> None:
    profile = load_profile(PROFILES_DIR / "handwerk.yaml")

    result = assess(
        text="Heizung komplett ausgefallen",
        received_on=DAY,
        today=DAY,
        status=ItemStatus.PROCESSED,
        category=profile.category("kunden"),
        tone="anliegen",
        urgent_keywords=profile.urgent_keywords,
    )

    assert result is not None and result.relevance == Relevance.TODAY and result.by_code


def test_local_date_uses_berlin_time() -> None:
    late_evening_utc = datetime(2026, 12, 31, 23, 30, tzinfo=UTC)

    assert local_date(late_evening_utc) == date(2027, 1, 1)
    assert local_date(late_evening_utc.replace(tzinfo=None)) == date(2027, 1, 1)


# --- profile configuration ---


def test_profiles_define_the_proposed_categories() -> None:
    fitness = load_profile(PROFILES_DIR / "fitness.yaml")

    assert fitness.category_keys == [
        "mitglieder",
        "finanzen",
        "lieferanten_partner",
        "behoerden_versicherungen",
        "physio_hinweis",
        "werbung_newsletter",
        "sonstiges",
    ]
    assert [c.key for c in fitness.categories if c.advertising] == ["werbung_newsletter"]
    assert fitness.fallback_category == "sonstiges"
    handwerk = load_profile(PROFILES_DIR / "handwerk.yaml")
    assert "notfall" in handwerk.urgent_keywords


def _profile_data(**changes: object) -> dict:
    data = load_profile(PROFILES_DIR / "fitness.yaml").model_dump()
    data.update(changes)
    return data


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"fallback_category": None}, "fallback_category"),
        ({"fallback_category": "spam"}, "fallback_category"),
        ({"categories": [], "fallback_category": "sonstiges"}, "needs categories"),
    ],
)
def test_invalid_category_configuration_is_rejected(changes: dict, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        Profile.model_validate(_profile_data(**changes))


def test_duplicate_categories_are_rejected() -> None:
    data = _profile_data()
    data["categories"] = [*data["categories"], data["categories"][0]]

    with pytest.raises(ValueError, match="duplicate categories"):
        Profile.model_validate(data)


# --- pipeline and heuristic fake ---


def _item(session: Session, text: str, status: ItemStatus = ItemStatus.NEW) -> InboxItem:
    item = InboxItem(
        source=ItemSource.UPLOAD,
        raw_content_ref="unused",
        filename="fiktiv.eml",
        text=text,
        status=status,
        received_at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def test_pipeline_stores_category_and_tone(session: Session, profile: Profile) -> None:
    item = _item(session, "Unser Newsletter: 20 % Rabatt. Hier abmelden.")

    process_item(session, item, profile, LLMClient(FakeProvider()))

    stored = session.exec(select(Classification)).one()
    assert stored.category == "werbung_newsletter"
    assert stored.subcategory == "newsletter"
    assert stored.tone == "werbung"


def test_categorisation_changes_no_status_and_deletes_nothing(
    session: Session, profile: Profile
) -> None:
    """Advertising is only shown separately: nothing is deleted, moved or approved."""
    item = _item(session, "Newsletter mit Rabatt, abmelden hier.")

    result = process_item(session, item, profile, LLMClient(FakeProvider()))

    assert result.status in {ItemStatus.PROCESSED, ItemStatus.NEEDS_MANUAL_REVIEW}
    assert len(session.exec(select(InboxItem)).all()) == 1


def test_heuristic_fake_answers_without_categories_for_profiles_without_them(
    profile: Profile,
) -> None:
    bare = Profile.model_validate(_profile_data(categories=[], fallback_category=None))

    call = LLMClient(FakeProvider()).classify("Ich kündige.", bare)

    assert call.ok and call.output is not None
    assert call.output.category is None and call.output.tone is None
    assert "<kategorien>" not in call.prompt_text


def test_category_without_profile_categories_is_invalid() -> None:
    bare = Profile.model_validate(_profile_data(categories=[], fallback_category=None))
    answer = '{"document_type": "sonstiges", "confidence": 0.9, "category": "x", "tone": "info"}'

    call = LLMClient(FakeProvider([answer])).classify("x", bare)

    assert not call.ok and call.error is not None and "no categories" in call.error


# --- list view ---


def _stored(
    session: Session,
    name: str,
    text: str,
    category: str | None,
    tone: str | None,
    status: ItemStatus = ItemStatus.PROCESSED,
) -> int:
    item = InboxItem(
        source=ItemSource.UPLOAD,
        raw_content_ref="unused",
        filename=name,
        text=text,
        status=status,
        received_at=datetime(2026, 12, 1, 9, 0, tzinfo=UTC),
    )
    session.add(item)
    session.commit()
    assert item.id is not None
    session.add(
        Classification(
            item_id=item.id,
            document_type="sonstiges",
            confidence=0.9,
            category=category,
            subcategory=None,
            tone=tone,
        )
    )
    session.commit()
    return item.id


@pytest.fixture
def listed(engine: Engine) -> Iterator[None]:
    with Session(engine) as session:
        _stored(session, "mahnung.eml", "1. Mahnung zur Rechnung", "finanzen", "anliegen")
        _stored(session, "frage.eml", "Haben Sie Kurse?", "mitglieder", "anliegen")
        _stored(session, "lob.eml", "Danke, alles super", "mitglieder", "info")
        _stored(session, "newsletter.eml", "Rabatt, abmelden", "werbung_newsletter", "werbung")
        _stored(
            session,
            "unklar.eml",
            "Newsletter",
            "werbung_newsletter",
            "werbung",
            ItemStatus.NEEDS_MANUAL_REVIEW,
        )
    app.dependency_overrides[get_today] = lambda: DAY
    yield


def test_list_shows_category_and_relevance(client: TestClient, listed: None) -> None:
    page = client.get("/inbox").text

    assert 'data-category="finanzen"' in page
    assert 'data-relevance="heute"' in page
    assert "Mahnung oder Zahlungserinnerung erkannt" in page
    assert 'data-relevance="info"' in page
    assert "Werbung und Newsletter (1)" in page


def test_advertising_has_its_own_view(client: TestClient, listed: None) -> None:
    inbox = client.get("/inbox").text
    ads = client.get("/inbox?ansicht=werbung").text

    assert "newsletter.eml" not in inbox
    # In manual review: stays in the inbox although the AI calls it advertising.
    assert "unklar.eml" in inbox
    assert "newsletter.eml" in ads
    assert "mahnung.eml" not in ads and "unklar.eml" not in ads
    assert "Nichts wird automatisch gelöscht oder verschoben" in ads


def test_filter_by_relevance_and_category(client: TestClient, listed: None) -> None:
    today = client.get("/inbox?relevanz=heute").text
    members = client.get("/inbox?kategorie=mitglieder").text
    unknown = client.get("/inbox?relevanz=sofort&kategorie=spam").text

    assert "mahnung.eml" in today and "frage.eml" not in today
    assert "Heute (1)" in today
    assert "frage.eml" in members and "lob.eml" in members and "mahnung.eml" not in members
    assert '<option value="mitglieder" selected>' in members
    assert "mahnung.eml" in unknown and "frage.eml" in unknown


def test_views_change_nothing(client: TestClient, listed: None, engine: Engine) -> None:
    with Session(engine) as session:
        before = [(i.id, i.status) for i in session.exec(select(InboxItem)).all()]

    client.get("/inbox?ansicht=werbung")
    client.get("/inbox?relevanz=unwichtig")

    with Session(engine) as session:
        assert [(i.id, i.status) for i in session.exec(select(InboxItem)).all()] == before


def test_detail_shows_category_as_ai_suggestion_and_rule_based_relevance(
    client: TestClient, engine: Engine
) -> None:
    with Session(engine) as session:
        item_id = _stored(session, "m.eml", "Zahlungserinnerung", "finanzen", "anliegen")

    page = client.get(f"/items/{item_id}").text

    assert 'id="relevance"' in page
    assert "Finanzen" in page
    assert "geprüft per Regel, nicht per KI" in page


# --- evaluation ---


def test_evaluation_reports_category_and_relevance(profile: Profile) -> None:
    report = evaluate(profile, LLMClient(FakeProvider()), SAMPLES_DIR)
    markdown = render_markdown(report)

    assert report.has_categorisation
    assert report.category_accuracy >= 0.9
    assert "Kategorie (Überblick)" in markdown
    assert "Relevanz: erwartet (Zeile) gegen berechnet (Spalte)" in markdown
