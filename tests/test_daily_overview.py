"""M20: daily overview, suggested responsibility and corrections of the categorisation."""

import re
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect
from sqlmodel import Session, select

from app.core.audit import HUMAN_ACTOR_MODEL
from app.core.db import make_engine
from app.core.migrations import alembic_config, migrate
from app.core.models import AuditEntry
from app.core.profiles import PROFILES_DIR
from app.inbox import cli
from app.inbox.corrections import (
    AUDIT_STEP,
    CorrectionError,
    correct_categorisation,
    correction_report,
    latest_corrections,
)
from app.inbox.models import (
    Classification,
    ClassificationCorrection,
    CorrectionField,
    InboxItem,
    ItemSource,
    ItemStatus,
)
from app.inbox.profiles import Profile, load_profile
from app.inbox.relevance import Relevance
from app.inbox.responsibility import Responsible, suggest_responsible
from app.inbox.retention import delete_item
from app.inbox.triage import list_rows
from app.inbox.web import MailboxSetup, get_mailbox_setup, get_today
from app.main import app

DAY = date(2026, 12, 1)


@pytest.fixture(scope="module")
def profile() -> Profile:
    return load_profile(PROFILES_DIR / "fitness.yaml")


def _store(
    session: Session,
    name: str,
    text: str,
    category: str | None,
    tone: str | None,
    *,
    subcategory: str | None = None,
    mailbox: str | None = None,
    status: ItemStatus = ItemStatus.PROCESSED,
) -> int:
    item = InboxItem(
        source=ItemSource.IMAP if mailbox else ItemSource.UPLOAD,
        raw_content_ref="unused",
        filename=name,
        text=text,
        status=status,
        mailbox=mailbox,
        content_hash=f"hash-{name}",
        received_at=datetime(2026, 11, 30, 9, 0, tzinfo=UTC),
    )
    session.add(item)
    session.commit()
    assert item.id is not None
    if category is not None or tone is not None:
        session.add(
            Classification(
                item_id=item.id,
                document_type="sonstiges",
                confidence=0.9,
                category=category,
                subcategory=subcategory,
                tone=tone,
            )
        )
        session.commit()
    return item.id


# --- responsibility ---


def test_responsibility_comes_from_profile_and_dunning_rule(profile: Profile) -> None:
    finance = profile.category("finanzen")
    authorities = profile.category("behoerden_versicherungen")
    members = profile.category("mitglieder")

    dunning = suggest_responsible(profile, members, "frage", dunning=True)
    sub = suggest_responsible(profile, finance, "mahnung", dunning=False)
    category = suggest_responsible(profile, authorities, None, dunning=False)
    default = suggest_responsible(profile, finance, "eingangsrechnung", dunning=False)
    none = suggest_responsible(profile, None, None, dunning=False)

    assert (dunning.responsible, dunning.source) == (Responsible.OWNER, "code")
    assert sub.responsible == Responsible.OWNER and "Mahnung" in sub.reason
    assert category.responsible == Responsible.OWNER
    assert (default.responsible, default.source) == (Responsible.OFFICE, "standard")
    assert none.responsible == Responsible.OFFICE


def test_invalid_responsibility_in_profile_is_rejected(profile: Profile) -> None:
    data = profile.model_dump()
    data["default_responsible"] = "chef"

    with pytest.raises(ValueError, match="default_responsible"):
        Profile.model_validate(data)


def test_both_profiles_define_responsibilities() -> None:
    for name in ("fitness", "handwerk"):
        loaded = load_profile(PROFILES_DIR / f"{name}.yaml")
        assert loaded.default_responsible == "buero"
        assert any(
            c.responsible == "inhaber" or any(s.responsible for s in c.subcategories)
            for c in loaded.categories
        )


# --- daily overview: every figure matches its list ---


@pytest.fixture
def mailbox_data(engine: Engine) -> Iterator[None]:
    with Session(engine) as session:
        _store(
            session,
            "mahnung.eml",
            "1. Mahnung zur Rechnung",
            "finanzen",
            "anliegen",
            subcategory="mahnung",
            mailbox="rechnung",
        )
        _store(
            session,
            "rechnung.eml",
            "Rechnung, zahlbar bis 15.12.2026",
            "finanzen",
            "info",
            subcategory="eingangsrechnung",
            mailbox="rechnung",
        )
        _store(
            session,
            "frist.eml",
            "Bitte Rückmeldung bis spätestens 02.12.2026",
            "mitglieder",
            "anliegen",
            subcategory="frage",
            mailbox="info",
        )
        _store(
            session,
            "frage.eml",
            "Haben Sie Kurse?",
            "mitglieder",
            "anliegen",
            subcategory="frage",
            mailbox="info",
        )
        _store(
            session,
            "lob.eml",
            "Danke, alles super",
            "mitglieder",
            "info",
            subcategory="lob_kritik",
            mailbox="fitness",
        )
        _store(
            session,
            "amt.eml",
            "Bescheid des Finanzamts",
            "behoerden_versicherungen",
            "info",
            mailbox="info",
        )
        _store(
            session,
            "newsletter.eml",
            "Rabatt, abmelden",
            "werbung_newsletter",
            "werbung",
            mailbox="fitness",
        )
        _store(
            session,
            "neu.eml",
            "Noch nicht verarbeitet",
            None,
            None,
            mailbox="info",
            status=ItemStatus.NEW,
        )
        _store(
            session,
            "pruefen.eml",
            "Unklar",
            "sonstiges",
            "info",
            status=ItemStatus.NEEDS_MANUAL_REVIEW,
        )
        _store(
            session,
            "erledigt.eml",
            "1. Mahnung, erledigt",
            "finanzen",
            "anliegen",
            mailbox="rechnung",
            status=ItemStatus.DONE,
        )
        _store(
            session,
            "verworfen.eml",
            "Danke",
            "mitglieder",
            "info",
            mailbox="info",
            status=ItemStatus.REJECTED,
        )
    app.dependency_overrides[get_today] = lambda: DAY
    app.dependency_overrides[get_mailbox_setup] = MailboxSetup
    yield


def _figures(html: str) -> dict[str, tuple[int, str]]:
    """Every linked number on the daily overview: id -> (number, link)."""
    figures = {}
    for href, label, value in re.findall(
        r'<a href="([^"]+)"[^>]*data-stat="([^"]+)">.*?data-value>(\d+)<', html, flags=re.S
    ):
        figures[f"stat:{label}"] = (int(value), href.replace("&amp;", "&"))
    for href, key, value in re.findall(
        r'<a href="([^"]+)" data-figure="([^"]+)"[^>]*>(\d+)</a>', html
    ):
        figures[key] = (int(value), href.replace("&amp;", "&"))
    return figures


def test_every_figure_of_the_daily_overview_matches_its_list(
    client: TestClient, mailbox_data: None
) -> None:
    page = client.get("/inbox/tagesuebersicht")
    figures = _figures(page.text)

    assert page.status_code == 200
    # 4 relevance levels + advertising; 4 mailbox lines (info, fitness, rechnung, none) and
    # 2 responsibility lines with 4 levels each.
    assert len(figures) == 5 + 4 * 4 + 2 * 4
    for key, (count, href) in figures.items():
        listing = client.get(href).text
        assert listing.count("data-item=") == count, (key, href)


def test_daily_overview_figures_add_up(client: TestClient, mailbox_data: None) -> None:
    figures = _figures(client.get("/inbox/tagesuebersicht").text)

    totals = {
        r: figures[f"stat:{label}"][0]
        for r, label in (
            (Relevance.TODAY, "Heute"),
            (Relevance.WEEK, "Diese Woche"),
            (Relevance.INFO, "Nur Info"),
            (Relevance.UNIMPORTANT, "Unwichtig"),
        )
    }
    for relevance, total in totals.items():
        mailboxes = sum(
            figures[f"{m}-{relevance.value}"][0] for m in ("info", "fitness", "rechnung", "ohne")
        )
        people = sum(figures[f"{p}-{relevance.value}"][0] for p in ("inhaber", "buero"))
        assert mailboxes == total == people, relevance
    # Dunning letter and the deadline tomorrow are today; finished items are not counted.
    assert totals[Relevance.TODAY] == 2
    assert figures["stat:Werbung und Newsletter"][0] == 1
    assert sum(totals.values()) == 8


def test_daily_overview_lists_today_with_responsibility(
    client: TestClient, mailbox_data: None
) -> None:
    page = client.get("/inbox/tagesuebersicht").text
    today = re.findall(r'data-today-item="(\d+)"', page)

    assert len(today) == 2
    # The owner's item (dunning letter) comes first.
    assert page.index("mahnung.eml") < page.index("frist.eml")
    assert "Mahnung oder Zahlungserinnerung erkannt" in page
    assert "Inhaber" in page and "Büro" in page


def test_list_filters_by_responsibility_and_items_without_mailbox(
    client: TestClient, mailbox_data: None
) -> None:
    owner = client.get("/inbox?zustaendig=inhaber").text
    office = client.get("/inbox?zustaendig=buero").text
    uploads = client.get("/inbox?mailbox=ohne").text

    assert "mahnung.eml" in owner and "amt.eml" in owner and "lob.eml" in owner
    assert "frage.eml" not in owner and "frage.eml" in office
    # Finished items have no responsibility.
    assert "erledigt.eml" not in owner and "erledigt.eml" not in office
    assert "pruefen.eml" in uploads and "frage.eml" not in uploads
    assert 'data-responsible="inhaber"' in owner


def test_daily_overview_changes_nothing(
    client: TestClient, mailbox_data: None, engine: Engine
) -> None:
    with Session(engine) as session:
        before = [(i.id, i.status) for i in session.exec(select(InboxItem)).all()]

    client.get("/inbox/tagesuebersicht")

    with Session(engine) as session:
        assert [(i.id, i.status) for i in session.exec(select(InboxItem)).all()] == before
        assert session.exec(select(AuditEntry)).all() == []


def test_inbox_page_links_to_the_daily_overview(client: TestClient) -> None:
    assert 'href="/inbox/tagesuebersicht"' in client.get("/inbox").text


# --- corrections ---


def _correct(client: TestClient, item_id: int, **form: str) -> object:
    data = {"einstufung": "mitglieder.frage", "ton": "anliegen", "zustaendig": "buero"} | form
    return client.post(f"/items/{item_id}/correct", data=data, follow_redirects=False)


def test_correction_is_stored_audited_and_shown(client: TestClient, engine: Engine) -> None:
    app.dependency_overrides[get_today] = lambda: DAY
    with Session(engine) as session:
        item_id = _store(
            session, "frage.eml", "Haben Sie Kurse?", "finanzen", "anliegen", subcategory="zahlung"
        )

    response = _correct(
        client, item_id, einstufung="mitglieder.frage", ton="info", zustaendig="inhaber"
    )

    assert response.status_code == 303
    with Session(engine) as session:
        corrections = session.exec(select(ClassificationCorrection)).all()
        audit = session.exec(select(AuditEntry).where(AuditEntry.step == AUDIT_STEP)).all()
        item = session.get(InboxItem, item_id)
        classification = session.exec(select(Classification)).one()
    assert {c.field for c in corrections} == set(CorrectionField)
    assert {(c.field, c.suggested_value, c.corrected_value) for c in corrections} >= {
        (CorrectionField.CATEGORY, "finanzen", "mitglieder"),
        (CorrectionField.TONE, "anliegen", "info"),
        (CorrectionField.RESPONSIBLE, "buero", "inhaber"),
    }
    # The AI result itself stays unchanged, the status too.
    assert (classification.category, classification.tone) == ("finanzen", "anliegen")
    assert item is not None and item.status == ItemStatus.PROCESSED
    assert len(audit) == 4
    assert all(e.model == HUMAN_ACTOR_MODEL for e in audit)
    assert {e.model_params["field"] for e in audit} == {f.value for f in CorrectionField}
    assert all(e.model_params["actor"] == "testuser" for e in audit)

    detail = client.get(f"/items/{item_id}").text
    listing = client.get("/inbox").text
    trail = client.get(f"/items/{item_id}/audit").text
    assert 'id="category-corrected"' in detail
    assert "aus korrigierter Einstufung" in detail
    assert 'data-responsible="inhaber"' in detail
    assert "data-corrected" in listing and 'data-relevance="info"' in listing
    assert 'data-correction="category"' in trail and "finanzen → mitglieder" in trail


def test_correction_never_lowers_a_hard_urgency(client: TestClient, engine: Engine) -> None:
    app.dependency_overrides[get_today] = lambda: DAY
    with Session(engine) as session:
        item_id = _store(
            session, "m.eml", "2. Mahnung", "finanzen", "anliegen", subcategory="mahnung"
        )

    _correct(client, item_id, einstufung="werbung_newsletter.werbung", ton="werbung")

    listing = client.get("/inbox").text
    assert 'data-relevance="heute"' in listing
    assert "m.eml" not in client.get("/inbox?ansicht=werbung").text


def test_unchanged_values_store_nothing(client: TestClient, engine: Engine) -> None:
    with Session(engine) as session:
        item_id = _store(session, "f.eml", "Frage", "mitglieder", "anliegen", subcategory="frage")

    _correct(client, item_id)

    with Session(engine) as session:
        assert session.exec(select(ClassificationCorrection)).all() == []
        assert session.exec(select(AuditEntry)).all() == []


@pytest.mark.parametrize(
    ("form", "message"),
    [
        ({"einstufung": "spam"}, "Unbekannte Kategorie"),
        ({"einstufung": "finanzen.frage"}, "gehört nicht zur gewählten Kategorie"),
        ({"ton": "wütend"}, "Unbekannter Ton"),
        ({"zustaendig": "chef"}, "Inhaber oder Büro"),
    ],
)
def test_invalid_corrections_are_rejected(
    client: TestClient, engine: Engine, form: dict[str, str], message: str
) -> None:
    with Session(engine) as session:
        item_id = _store(session, "f.eml", "Frage", "finanzen", "anliegen")

    response = _correct(client, item_id, **form)

    assert response.status_code == 422
    assert message in response.text
    with Session(engine) as session:
        assert session.exec(select(ClassificationCorrection)).all() == []


def test_item_without_classification_cannot_be_corrected(
    session: Session, profile: Profile
) -> None:
    item_id = _store(session, "neu.eml", "Neu", None, None, status=ItemStatus.NEW)
    item = session.get(InboxItem, item_id)
    assert item is not None

    with pytest.raises(CorrectionError, match="noch nicht eingestuft"):
        correct_categorisation(
            session,
            item,
            profile,
            actor="t",
            category="mitglieder",
            subcategory=None,
            tone="info",
            responsible="buero",
            suggested_responsible="buero",
        )


def _fix(session: Session, profile: Profile, item_id: int, category: str, sub: str | None) -> None:
    item = session.get(InboxItem, item_id)
    assert item is not None
    correct_categorisation(
        session,
        item,
        profile,
        actor="t",
        category=category,
        subcategory=sub,
        tone="anliegen",
        responsible="buero",
        suggested_responsible="buero",
    )


def test_report_counts_the_current_correction_against_the_original_suggestion(
    session: Session, profile: Profile
) -> None:
    first = _store(session, "a.eml", "A", "finanzen", "anliegen")
    second = _store(session, "b.eml", "B", "finanzen", "anliegen")
    third = _store(session, "c.eml", "C", "finanzen", "anliegen")
    _store(session, "d.eml", "D", "mitglieder", "anliegen")
    _fix(session, profile, first, "sonstiges", None)
    _fix(session, profile, first, "mitglieder", None)  # supersedes the first correction
    _fix(session, profile, second, "mitglieder", None)
    _fix(session, profile, third, "sonstiges", None)
    _fix(session, profile, third, "finanzen", None)  # set back: does not count

    report = correction_report(session, profile)

    assert report.categorised == 4
    assert report.corrected_items == 2
    assert report.by_field[CorrectionField.CATEGORY] == 2
    assert [(p.field, p.suggested, p.corrected, p.count) for p in report.pairs] == [
        (CorrectionField.CATEGORY, "finanzen", "mitglieder", 2)
    ]
    assert report.by_category["finanzen"] == (2, 3)
    current = latest_corrections(session, [c.id or 0 for c in session.exec(select(Classification))])
    assert len(current) == 3


def test_corrections_survive_deletion_detached(session: Session, profile: Profile) -> None:
    item_id = _store(session, "a.eml", "A", "finanzen", "anliegen")
    _fix(session, profile, item_id, "mitglieder", None)

    delete_item(session, item_id)
    new_id = _store(session, "neu.eml", "Neu", "finanzen", "anliegen")

    correction = session.exec(select(ClassificationCorrection)).one()
    assert (correction.item_id, correction.classification_id) == (None, None)
    assert correction_report(session, profile).corrected_items == 1
    rows = {row.item.id: row for row in list_rows(session, profile, DAY)}
    # A reused id never inherits the correction.
    assert rows[new_id].category is not None and rows[new_id].category.key == "finanzen"


def test_reprocessing_detaches_corrections(client: TestClient, engine: Engine) -> None:
    with Session(engine) as session:
        item_id = _store(
            session, "a.eml", "Hallo", "finanzen", "anliegen", status=ItemStatus.NEEDS_MANUAL_REVIEW
        )
    _correct(client, item_id, einstufung="mitglieder")

    client.post(f"/items/{item_id}/reprocess", follow_redirects=False)

    with Session(engine) as session:
        correction = session.exec(
            select(ClassificationCorrection).where(
                ClassificationCorrection.field == CorrectionField.CATEGORY
            )
        ).one()
        assert correction.classification_id is None
        steps = [e.step for e in session.exec(select(AuditEntry)).all()]
    assert AUDIT_STEP in steps and "reprocess" in steps
    assert 'id="category-corrected"' not in client.get(f"/items/{item_id}").text


def test_corrections_report_page_and_cli(
    client: TestClient,
    engine: Engine,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    with Session(engine) as session:
        for name in ("a.eml", "b.eml"):
            item_id = _store(session, name, "Text", "finanzen", "anliegen")
            _correct(client, item_id, einstufung="mitglieder.frage")

    page = client.get("/inbox/korrekturen").text
    monkeypatch.setattr(cli, "engine", engine)
    assert cli.main(["corrections"]) == 0
    out = capsys.readouterr().out

    assert "data-corrected-items>2<" in page
    assert 'data-pair="category:finanzen:mitglieder"' in page
    assert "Profil prüfen" in page
    assert "2 von 2 eingestuften Eingängen korrigiert" in out
    assert "Kategorie: Finanzen → Mitglieder (2×)" in out


def test_correction_migration_can_be_rolled_back(tmp_path: Path) -> None:
    engine = make_engine(f"sqlite:///{tmp_path / 'db.sqlite'}")
    migrate(engine, "0005")

    migrate(engine, "0006")
    assert "classificationcorrection" in inspect(engine).get_table_names()

    command.downgrade(alembic_config(engine), "0005")
    assert "classificationcorrection" not in inspect(engine).get_table_names()
