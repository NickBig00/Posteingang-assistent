"""M18: pseudonymisation before every LLM call, restore only inside the application."""

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from sqlmodel import Session, select

from app.core.llm.base import LLMTask
from app.core.llm.fake import FakeProvider
from app.core.members import Member, member_names
from app.core.models import AuditEntry
from app.core.profiles import PROFILES_DIR
from app.core.pseudonymization import (
    EntityType,
    Pseudonymizer,
    RuleBasedNameRecognizer,
)
from app.inbox import cli
from app.inbox.llm.client import LLMClient
from app.inbox.models import InboxItem, ItemSource, ItemStatus, Suggestion
from app.inbox.pipeline import process_item
from app.inbox.profiles import Profile, load_profile
from app.inbox.pseudonymization_eval import (
    DEFAULT_CASES,
    CaseSet,
    evaluate_pseudonymization,
    load_cases,
    write_pseudonymization_report,
)

ROOT = Path(__file__).resolve().parent.parent
CLASSIFY_KUENDIGUNG = json.dumps(
    {
        "document_type": "kuendigung",
        "confidence": 0.95,
        "category": "mitglieder",
        "subcategory": "kuendigung",
        "tone": "anliegen",
    }
)


@pytest.fixture
def profile() -> Profile:
    return load_profile(PROFILES_DIR / "fitness.yaml")


def _sent(text: str, members: list[str] | None = None) -> str:
    return Pseudonymizer(members or []).pseudonymize(text).texts[0]


# --- patterns -------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Mail an erika.beispiel@example.com bitte", "Mail an [EMAIL_1] bitte"),
        ("Tel. 0151 23456789.", "Tel. [TELEFON_1]."),
        ("Rückruf: +49 (0)30 1234567", "Rückruf: [TELEFON_1]"),
        ("Fax 030/1234567 oder 030-123 45 68", "Fax [TELEFON_1] oder [TELEFON_2]"),
        ("Tel 0049 89 12345678", "Tel [TELEFON_1]"),
        ("IBAN DE89 3704 0044 0532 0130 00 danke", "IBAN [IBAN_1] danke"),
        ("IBAN DE02120300000000202051.", "IBAN [IBAN_1]."),
    ],
)
def test_patterns_are_replaced(text: str, expected: str) -> None:
    assert _sent(text) == expected


@pytest.mark.parametrize(
    "text",
    [
        "Mitgliedsnummer M-10001 zum 31.10.2026",
        "Betrag 1.362,00 EUR, Positionen 362,00 und 1000,00",
        "Vertragsbeginn 2023-06-01, Rechnung RE-2026-0042, Auftrag A-2026-001",
        "PLZ 01234 Dresden, Hausnummer 12",
        "Gibt es zum Beispiel Kurse am Wochenende?",
        "Mit freundlichen Grüßen\nIhr FitDemo Team",
        "Mit freundlichen Grüßen\nReinigungsservice Muster GmbH",
        "Sehr geehrte Damen und Herren,",
        "Telefonnummer 12345",
    ],
)
def test_no_false_alarms_on_ordinary_business_text(text: str) -> None:
    assert _sent(text) == text


# --- names ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("Sehr geehrte Frau Muster,", "Muster"),
        ("Sehr geehrter Herr Dr. Tom Test,", "Tom Test"),
        ("Hallo, mein Name ist Paula Platzhalter und", "Paula Platzhalter"),
        ("Hi, ich bin Mia Testfall und", "Mia Testfall"),
        ("Hallo Jonas,\n\nwie geht es?", "Jonas"),
        ("Von: Karl Kunde <karl@example.com>", "Karl Kunde"),
        ("Name: Sara Fiktiv\nNachricht: Hallo", "Sara Fiktiv"),
        ("Mit freundlichen Grüßen\nErika Beispiel", "Erika Beispiel"),
        ("Viele Grüße\n\nOle Ausgedacht", "Ole Ausgedacht"),
        ("LG\nLina", "Lina"),
        ("Sehr geehrte Frau Meyer-Beispiel,", "Meyer-Beispiel"),
    ],
)
def test_local_recognizer_finds_names_by_context(text: str, name: str) -> None:
    assert name in RuleBasedNameRecognizer().find_names(text)
    assert name not in _sent(text)


def test_member_list_finds_names_without_context() -> None:
    text = "Ich trainiere oft mit Lina Probe zusammen."
    assert "Lina Probe" in _sent(text)  # no context: the local recogniser misses it
    assert _sent(text, ["Lina Probe"]) == "Ich trainiere oft mit [NAME_1] zusammen."


def test_member_name_inside_a_word_is_not_replaced() -> None:
    assert _sent("Probetraining am Montag", ["Probe"]) == "Probetraining am Montag"


def test_email_wins_over_name_inside_it() -> None:
    sent = _sent("Von: Erika Beispiel <erika.beispiel@example.com>", ["Erika Beispiel"])
    assert sent == "Von: [NAME_1] <[EMAIL_1]>"


# --- mapping and restore --------------------------------------------------------------


def test_same_value_gets_same_placeholder_across_texts() -> None:
    pseudo = Pseudonymizer().pseudonymize(
        "Hallo Erika Beispiel, Ihre Kündigung ist bestätigt.",
        "Mit freundlichen Grüßen\nErika Beispiel\nerika@example.com",
    )
    assert pseudo.texts == [
        "Hallo [NAME_1], Ihre Kündigung ist bestätigt.",
        "Mit freundlichen Grüßen\n[NAME_1]\n[EMAIL_1]",
    ]
    assert pseudo.mapping == {"[NAME_1]": "Erika Beispiel", "[EMAIL_1]": "erika@example.com"}
    assert pseudo.counts == {"NAME": 1, "EMAIL": 1}


def test_restore_puts_originals_back_and_keeps_unknown() -> None:
    pseudo = Pseudonymizer().pseudonymize("Mail: a.b@example.com")
    assert pseudo.restore("an [EMAIL_1] und [NAME_9]") == "an a.b@example.com und [NAME_9]"
    assert pseudo.unknown_placeholders("an [EMAIL_1] und [NAME_9]") == ["[NAME_9]"]
    assert pseudo.restore_json({"x": ["[EMAIL_1]", 3], "y": None}) == {
        "x": ["a.b@example.com", 3],
        "y": None,
    }


def test_mapping_is_not_in_repr() -> None:
    pseudo = Pseudonymizer().pseudonymize("Mail: a.b@example.com")
    assert "example.com" not in repr(pseudo)


# --- LLM client -----------------------------------------------------------------------

DOCUMENT = (
    "Von: Erika Beispiel <erika.beispiel@example.com>\n\n"
    "Ich kündige M-10001 zum 31.10.2026. Telefon 0151 23456789, IBAN DE89 3704 0044 0532 0130 00."
    "\n\nMit freundlichen Grüßen\nErika Beispiel"
)
SECRETS = ("Erika", "Beispiel", "erika.beispiel@example.com", "0151 23456789", "DE89")


def _assert_pseudonymized(fake: FakeProvider) -> None:
    assert fake.calls
    for _, system, user in fake.calls:
        for secret in SECRETS:
            assert secret not in system and secret not in user


def test_classify_sends_only_pseudonymized_text(profile: Profile) -> None:
    fake = FakeProvider([CLASSIFY_KUENDIGUNG])
    call = LLMClient(fake).classify(DOCUMENT, profile)
    assert call.ok
    _assert_pseudonymized(fake)
    assert "[NAME_1]" in fake.calls[0][2] and "M-10001" in fake.calls[0][2]
    assert call.pseudonymized == {"NAME": 1, "EMAIL": 1, "TELEFON": 1, "IBAN": 1}


def test_extract_restores_placeholders_before_validation(profile: Profile) -> None:
    answer = json.dumps(
        {
            "name": "[NAME_1]",
            "mitgliedsnummer": "M-10001",
            "eingangsdatum": None,
            "gewuenschtes_kuendigungsdatum": "2026-10-31",
        }
    )
    fake = FakeProvider([answer])
    call = LLMClient(fake).extract(DOCUMENT, profile.document_type("kuendigung"))
    assert call.ok and call.output is not None
    assert call.output.model_dump()["name"] == "Erika Beispiel"
    _assert_pseudonymized(fake)


def test_extract_with_made_up_placeholder_is_invalid(profile: Profile) -> None:
    answer = json.dumps(
        {
            "name": "[NAME_7]",
            "mitgliedsnummer": "M-10001",
            "eingangsdatum": None,
            "gewuenschtes_kuendigungsdatum": None,
        }
    )
    call = LLMClient(FakeProvider([answer])).extract(DOCUMENT, profile.document_type("kuendigung"))
    assert not call.ok
    assert call.error == "invalid output: 1 unknown placeholder(s)"


def test_draft_pseudonymizes_template_and_document_and_restores_answer(
    profile: Profile,
) -> None:
    fake = FakeProvider()  # heuristic: answers with the template
    template = "Hallo Erika Beispiel,\n\nwir bestätigen Ihre Kündigung zum 31.10.2026."
    call = LLMClient(fake).draft(template, DOCUMENT, profile)
    assert call.output == template
    _assert_pseudonymized(fake)


def test_member_names_are_used(profile: Profile) -> None:
    fake = FakeProvider(['{"document_type": "sonstiges", "confidence": 0.9}'])
    client = LLMClient(fake)
    client.use_member_names(["Jonas Demo"])
    client.classify("Ich trainiere mit Jonas Demo.", profile)
    assert "Jonas Demo" not in fake.calls[0][2]


# --- pipeline -------------------------------------------------------------------------


def _member(session: Session) -> None:
    session.add(
        Member(
            member_number="M-10001",
            name="Erika Beispiel",
            email="erika.beispiel@example.com",
            contract_start=date(2024, 3, 1),
            minimum_term_months=12,
            notice_period_months=1,
            renewal_period_months=1,
            monthly_fee_eur=Decimal("39.90"),
        )
    )
    session.commit()


def test_pipeline_sends_pseudonymized_data_and_audits_counts(
    session: Session, profile: Profile
) -> None:
    _member(session)
    assert member_names(session) == ["Erika Beispiel"]
    text = "Ich kündige meine Mitgliedschaft M-10001 zum 31.10.2026. Gruß, Erika Beispiel"
    item = InboxItem(source=ItemSource.UPLOAD, raw_content_ref="x", text=text)
    session.add(item)
    session.commit()
    session.refresh(item)

    def respond(task: LLMTask, system: str, user: str) -> str:
        if task == "classify":
            return CLASSIFY_KUENDIGUNG
        if task == "extract":
            return json.dumps(
                {
                    "name": "[NAME_1]",
                    "mitgliedsnummer": "M-10001",
                    "eingangsdatum": "2026-09-14",
                    "gewuenschtes_kuendigungsdatum": "2026-10-31",
                }
            )
        return user.split("<vorlage>\n", 1)[1].split("\n</vorlage>", 1)[0]

    fake = FakeProvider(respond)
    process_item(session, item, profile, LLMClient(fake))

    tasks = [task for task, _, _ in fake.calls]
    assert "classify" in tasks and "extract" in tasks
    for _, system, user in fake.calls:
        assert "Erika" not in user and "Beispiel" not in user and "Erika" not in system
    # LLM steps only; the health pre-filter (M17) writes its own entry without content.
    entries = [e for e in session.exec(select(AuditEntry)).all() if e.step != "health_filter"]
    assert entries
    assert all(e.model_params.get("pseudonymized", {}).get("NAME") == 1 for e in entries)
    suggestion = session.exec(select(Suggestion)).first()
    if suggestion is not None and suggestion.draft_text:
        assert "[NAME_" not in suggestion.draft_text
    assert item.status in (ItemStatus.PROCESSED, ItemStatus.NEEDS_MANUAL_REVIEW)


# --- evaluation -----------------------------------------------------------------------


def test_evaluation_report_is_written(tmp_path: Path) -> None:
    cases = load_cases(ROOT / DEFAULT_CASES)
    report = evaluate_pseudonymization(cases)
    assert len(report.cases) == len(cases.cases) >= 20
    for entity_type in (EntityType.EMAIL, EntityType.TELEFON, EntityType.IBAN):
        assert report.scores[entity_type].detection_rate == 1.0
    assert report.total.detection_rate >= 0.9
    markdown, json_path = write_pseudonymization_report(report, tmp_path, DEFAULT_CASES)
    data = json.loads(json_path.read_text(encoding="utf-8"))
    assert data["cases"] == len(cases.cases)
    content = markdown.read_text(encoding="utf-8")
    assert "Erkennungsrate" in content and "Fehlalarme" in content
    # The report names case ids and types only, never the texts.
    assert "erika.beispiel@example.com" not in content


def test_evaluation_counts_misses_and_false_alarms() -> None:
    case_set = CaseSet.model_validate(
        {
            "synthetic": True,
            "cases": [
                {
                    "id": "miss",
                    "text": "Mein Trainer Felix sagt hallo.",
                    "entities": [{"type": "NAME", "value": "Felix"}],
                },
                {
                    "id": "alarm",
                    "text": "Sehr geehrte Frau Sonne, danke.",
                    "entities": [],
                },
            ],
        }
    )
    report = evaluate_pseudonymization(case_set)
    assert report.scores[EntityType.NAME].expected == 1
    assert report.scores[EntityType.NAME].found == 0
    assert report.scores[EntityType.NAME].false_alarms == 1
    assert report.cases_with_leak == 1


def test_evaluation_rejects_non_synthetic_data(tmp_path: Path) -> None:
    path = tmp_path / "cases.json"
    path.write_text(json.dumps({"synthetic": False, "cases": []}), encoding="utf-8")
    with pytest.raises(ValueError, match="synthetic"):
        load_cases(path)


def test_cli_evaluate_pseudonymization(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    code = cli.main(
        ["evaluate-pseudonymization", "--cases", str(ROOT / DEFAULT_CASES), "--out", str(tmp_path)]
    )
    assert code == 0
    assert "Erkennungsrate" in capsys.readouterr().out
    assert (tmp_path / "pseudonymisierung.md").is_file()


def test_committed_report_is_current() -> None:
    committed = json.loads(
        (ROOT / "docs/evaluation/pseudonymisierung.json").read_text(encoding="utf-8")
    )
    report = evaluate_pseudonymization(load_cases(ROOT / DEFAULT_CASES))
    assert committed["detection_rate"] == round(report.total.detection_rate, 4)
    assert committed["false_alarms"] == report.total.false_alarms
