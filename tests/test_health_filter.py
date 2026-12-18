"""Health pre-filter before every AI call (ROADMAP M17)."""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.core.approval import ReviewDecision
from app.core.audit import hash_input
from app.core.llm.base import LLMTask
from app.core.llm.fake import FakeProvider
from app.core.models import AuditEntry, AuditOutput
from app.core.profiles import PROFILES_DIR
from app.inbox.health_filter import (
    HEALTH_FILTER_STEP,
    HEALTH_FILTER_VERSION,
    HOLD_REASON,
    PHYSIO_ACTION,
    RULE_ACTOR_MODEL,
    is_health_hold,
    mentions_health,
)
from app.inbox.ingest.service import import_samples
from app.inbox.llm.client import LLMClient
from app.inbox.models import (
    Classification,
    Extraction,
    InboxItem,
    ItemSource,
    ItemStatus,
    Suggestion,
)
from app.inbox.pipeline import process_item
from app.inbox.profiles import Profile, load_profile
from app.inbox.review import execute_item, final_text, reprocess_item, review_item
from app.inbox.web import get_llm_client
from app.main import app
from tests.conftest import SAMPLES_DIR

CASES_FILE = Path(__file__).parent.parent / "samples" / "health_filter" / "cases.json"
CASES: list[dict[str, object]] = json.loads(CASES_FILE.read_text(encoding="utf-8"))["cases"]
HEALTH_TEXT = "Betreff: Vertragspause\n\nIch bin krankgeschrieben, bitte Vertrag M-10001 pausieren."
CLASSIFY_OK = (
    '{"document_type": "kuendigung", "confidence": 0.93, '
    '"category": "sonstiges", "tone": "anliegen"}'
)
KUENDIGUNG = json.dumps(
    {
        "name": "Erika Beispiel",
        "mitgliedsnummer": "M-10001",
        "eingangsdatum": "2026-09-14",
        "gewuenschtes_kuendigungsdatum": "2026-10-31",
    }
)


@pytest.fixture
def profile() -> Profile:
    return load_profile(PROFILES_DIR / "fitness.yaml")


def _item(
    session: Session,
    text: str | None = HEALTH_TEXT,
    source: ItemSource = ItemSource.UPLOAD,
    raw_content_ref: str = "x",
    filename: str | None = None,
) -> InboxItem:
    item = InboxItem(source=source, raw_content_ref=raw_content_ref, text=text, filename=filename)
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def _audit(session: Session) -> list[AuditEntry]:
    return list(session.exec(select(AuditEntry).order_by(AuditEntry.id)).all())  # type: ignore[arg-type]


# --- Labelled synthetic test set -------------------------------------------------------


def test_labelled_set_is_balanced_and_synthetic() -> None:
    positives = [c for c in CASES if c["health"]]
    negatives = [c for c in CASES if not c["health"]]
    assert len(positives) >= 30 and len(negatives) >= 25
    assert len({c["id"] for c in CASES}) == len(CASES)
    # Only fictitious addresses (RFC 2606 reserved domain).
    for case in CASES:
        text = str(case["text"])
        if "@" in text:
            assert ".example" in text


@pytest.mark.parametrize("case", [c for c in CASES if c["health"]], ids=lambda c: str(c["id"]))
def test_every_health_case_is_caught(case: dict[str, object]) -> None:
    assert mentions_health(str(case["text"]))


@pytest.mark.parametrize(
    "case",
    [c for c in CASES if not c["health"] and not c.get("accepted_false_alarm")],
    ids=lambda c: str(c["id"]),
)
def test_no_false_alarm_on_ordinary_mail(case: dict[str, object]) -> None:
    assert not mentions_health(str(case["text"]))


def test_accepted_false_alarms_are_documented_and_still_hit() -> None:
    """Recall beats precision: these false alarms are known and cost only manual work."""
    accepted = [c for c in CASES if c.get("accepted_false_alarm")]
    assert accepted and all(not c["health"] for c in accepted)
    assert all(mentions_health(str(c["text"])) for c in accepted)
    negatives = [c for c in CASES if not c["health"]]
    assert len(accepted) / len(negatives) <= 0.15


def test_fitness_samples_pass_the_filter(session: Session, raw_dir: Path) -> None:
    """The demo data set contains no health data, so the evaluation is unaffected."""
    import_samples(session, SAMPLES_DIR, raw_dir)
    items = session.exec(select(InboxItem)).all()
    assert items
    assert not [i.filename for i in items if mentions_health(i.text, i.filename)]


@pytest.mark.parametrize(
    "text",
    [
        "Von: info@physio-studio.example",
        "Siehe https://physio-beispiel.example/kurse",
        "www.krankengymnastik-beispiel.example",
    ],
)
def test_addresses_and_links_are_ignored(text: str) -> None:
    assert not mentions_health(text)


def test_filename_and_empty_texts() -> None:
    assert mentions_health(None, "Attest_Mai.pdf")
    assert not mentions_health(None, None, "")


# --- Pipeline: no AI call on a hit -------------------------------------------------------


def test_hit_makes_no_ai_call(session: Session, profile: Profile) -> None:
    item = _item(session)
    fake = FakeProvider([CLASSIFY_OK, KUENDIGUNG])

    result = process_item(session, item, profile, LLMClient(fake))

    assert fake.calls == []
    assert result.status == ItemStatus.NEEDS_MANUAL_REVIEW
    assert result.reason == HOLD_REASON
    assert session.exec(select(Classification)).all() == []
    assert session.exec(select(Extraction)).all() == []


def test_hit_stores_the_physio_suggestion_not_marked_as_ai(
    session: Session, profile: Profile
) -> None:
    item = _item(session)

    process_item(session, item, profile, LLMClient(FakeProvider([])))

    suggestion = session.exec(select(Suggestion)).one()
    assert suggestion.action == PHYSIO_ACTION
    assert suggestion.draft_text is None
    assert suggestion.is_ai_suggestion is False
    assert is_health_hold(suggestion)


def test_hit_audit_entry_has_no_content(session: Session, profile: Profile) -> None:
    item = _item(session)

    process_item(session, item, profile, LLMClient(FakeProvider([])))

    entry = _audit(session)[0]
    assert len(_audit(session)) == 1
    assert entry.step == HEALTH_FILTER_STEP
    assert entry.model == RULE_ACTOR_MODEL
    assert entry.item_id == item.id
    assert entry.model_params == {"filter_version": HEALTH_FILTER_VERSION, "result": "treffer"}
    # The input hash is not derived from the mail, and nothing of the text is stored.
    assert entry.input_hash == hash_input(f"{HEALTH_FILTER_STEP}:{item.id}")
    assert entry.input_hash != hash_input(HEALTH_TEXT)
    assert entry.output_hash is None
    assert session.exec(select(AuditOutput)).all() == []
    dumped = entry.model_dump_json().lower()
    assert "krank" not in dumped and "pausieren" not in dumped


def test_no_hit_is_audited_and_processing_continues(session: Session, profile: Profile) -> None:
    item = _item(session, text="Ich kündige M-10001 zum 31.10.2026.")
    fake = FakeProvider([CLASSIFY_OK, KUENDIGUNG])

    result = process_item(session, item, profile, LLMClient(fake))

    assert result.status == ItemStatus.PROCESSED
    entries = _audit(session)
    assert [e.step for e in entries] == [HEALTH_FILTER_STEP, "classify", "extract"]
    assert entries[0].model_params["result"] == "kein_treffer"
    assert entries[0].id is not None and entries[1].id is not None
    assert entries[0].id < entries[1].id  # the filter ran before the first AI call


def test_health_term_in_filename_blocks_ocr(
    session: Session, profile: Profile, tmp_path: Path
) -> None:
    scan = tmp_path / "scan.png"
    scan.write_bytes(b"\x89PNG fake")
    item = _item(session, text=None, raw_content_ref=str(scan), filename="Attest.png")
    fake = FakeProvider(["irgendein Text"])

    result = process_item(session, item, profile, LLMClient(fake))

    assert fake.calls == []
    assert result.reason == HOLD_REASON


def test_ocr_text_is_checked_before_classification(
    session: Session, profile: Profile, tmp_path: Path
) -> None:
    scan = tmp_path / "scan.png"
    scan.write_bytes(b"\x89PNG fake")
    item = _item(session, text=None, raw_content_ref=str(scan), filename="scan.png")
    fake = FakeProvider(["Anbei die Diagnose meines Orthopäden.", CLASSIFY_OK])

    result = process_item(session, item, profile, LLMClient(fake))

    assert [task for task, _, _ in fake.calls] == ["ocr"]
    assert result.reason == HOLD_REASON
    steps = [e.step for e in _audit(session)]
    assert steps == [HEALTH_FILTER_STEP, "ocr", HEALTH_FILTER_STEP]


def test_imap_item_without_text_is_not_sent_to_ocr(
    session: Session, profile: Profile, tmp_path: Path
) -> None:
    scan = tmp_path / "scan.png"
    scan.write_bytes(b"\x89PNG fake")
    item = _item(session, text=None, source=ItemSource.IMAP, raw_content_ref=str(scan))
    fake = FakeProvider(["Text"])

    result = process_item(session, item, profile, LLMClient(fake))

    assert fake.calls == []
    assert result.status == ItemStatus.NEEDS_MANUAL_REVIEW
    assert result.reason == "kein Text extrahierbar"


def test_reprocessing_a_hit_still_makes_no_ai_call(session: Session, profile: Profile) -> None:
    item = _item(session)
    process_item(session, item, profile, LLMClient(FakeProvider([])))
    fake = FakeProvider([CLASSIFY_OK, KUENDIGUNG])

    result = reprocess_item(session, item, profile, LLMClient(fake), actor="buero")

    assert fake.calls == []
    assert result.reason == HOLD_REASON
    assert len(session.exec(select(Suggestion)).all()) == 1


# --- Human approval of the move -----------------------------------------------------------


def test_move_is_executed_only_after_human_approval(session: Session, profile: Profile) -> None:
    item = _item(session)
    process_item(session, item, profile, LLMClient(FakeProvider([])))
    with pytest.raises(ValueError):
        execute_item(session, item)

    review = review_item(session, item, ReviewDecision.APPROVED, "Antworttext", reviewer="buero")
    assert review.edited_text is None  # nothing to reply: the decision is about the move
    assert execute_item(session, item) is None
    assert item.status == ItemStatus.DONE
    assert final_text(session, item) is None


def test_move_suggestion_can_be_rejected(session: Session, profile: Profile) -> None:
    item = _item(session)
    process_item(session, item, profile, LLMClient(FakeProvider([])))

    review_item(session, item, ReviewDecision.REJECTED, reviewer="buero")

    assert item.status == ItemStatus.REJECTED


# --- Web -----------------------------------------------------------------------------------


@pytest.fixture
def no_ai_expected() -> Iterator[FakeProvider]:
    def responder(task: LLMTask, system: str, user: str) -> str:
        raise AssertionError(f"unexpected AI call: {task}")

    fake = FakeProvider(responder)
    app.dependency_overrides[get_llm_client] = lambda: LLMClient(fake)
    yield fake


def test_detail_page_shows_the_hold_without_ai_labels(
    client: TestClient, engine: Engine, no_ai_expected: FakeProvider
) -> None:
    mail = b"Subject: Pause\n\nIch hatte einen Unfall und bitte um Vertragspause."
    client.post("/items/upload", files={"file": ("mail.eml", mail)})
    client.post("/items/process")
    with Session(engine) as session:
        item_id = session.exec(select(InboxItem)).one().id

    detail = client.get(f"/items/{item_id}").text

    assert 'id="health-hold"' in detail
    assert "nicht an die KI gegeben" in detail
    assert "Ins Physio-Postfach verschieben" in detail
    assert 'name="edited_text"' not in detail
    assert "Neu verarbeiten" not in detail
    assert no_ai_expected.calls == []

    audit = client.get(f"/items/{item_id}/audit").text
    assert "Regel, keine KI" in audit
    assert HEALTH_FILTER_VERSION in audit
    assert "Unfall" not in audit


def test_web_flow_approve_and_mark_as_moved(
    client: TestClient, engine: Engine, no_ai_expected: FakeProvider
) -> None:
    mail = b"Subject: Rezept\n\nIch habe ein Rezept fuer Physiotherapie."
    client.post("/items/upload", files={"file": ("mail.eml", mail)})
    client.post("/items/process")
    with Session(engine) as session:
        item_id = session.exec(select(InboxItem)).one().id

    client.post(f"/items/{item_id}/review", data={"decision": "approved"})
    approved = client.get(f"/items/{item_id}").text
    assert "Als verschoben markieren" in approved
    client.post(f"/items/{item_id}/execute")

    with Session(engine) as session:
        item = session.get(InboxItem, item_id)
        assert item is not None and item.status == ItemStatus.DONE
    assert "Als ins Physio-Postfach verschoben markiert" in client.get(f"/items/{item_id}").text


def test_overview_pages_work_with_a_held_item(
    client: TestClient, engine: Engine, no_ai_expected: FakeProvider
) -> None:
    """A held item has no classification; list, daily overview and start page still render."""
    mail = b"Subject: Pause\n\nIch bin schwanger und bitte um Vertragspause."
    client.post("/items/upload", files={"file": ("mail.eml", mail)})
    client.post("/items/process")

    for path in ("/inbox", "/inbox/tagesuebersicht", "/inbox/korrekturen", "/"):
        response = client.get(path)
        assert response.status_code == 200, path
        assert "schwanger" not in response.text.lower()
