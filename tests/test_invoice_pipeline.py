"""Invoice check end to end (ROADMAP M21): real document text, AI fields from the fake."""

import json

import pytest
from fastapi.testclient import TestClient
from fpdf import FPDF
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.core.llm.base import LLMTask
from app.core.llm.fake import FakeProvider, prompt_section
from app.core.profiles import PROFILES_DIR
from app.inbox.ingest.normalize import normalize
from app.inbox.llm.client import LLMClient
from app.inbox.models import InboxItem, ItemSource, ItemStatus, RuleOutcome, RuleResult
from app.inbox.pipeline import process_item
from app.inbox.profiles import Profile, load_profile
from tests.conftest import SAMPLES_DIR

CLASSIFY = json.dumps(
    {
        "document_type": "rechnung",
        "confidence": 0.95,
        "category": "finanzen",
        "subcategory": "eingangsrechnung",
        "tone": "anliegen",
    }
)


@pytest.fixture
def profile() -> Profile:
    return load_profile(PROFILES_DIR / "fitness.yaml")


def _fields(**amounts: object) -> dict[str, object]:
    return {
        "lieferant": "Beispiel Lieferant GmbH",
        "rechnungsnummer": "R-2026-1",
        "rechnungsdatum": "2026-10-01",
        "e_rechnung": False,
        "betrag": None,
        "netto": None,
        "umsatzsteuer": None,
        "steuersatz": None,
        "positionen": None,
    } | amounts


def _client(extraction: dict[str, object]) -> LLMClient:
    def respond(task: LLMTask, system: str, user: str) -> str:
        if task == "classify":
            return CLASSIFY
        if task == "extract":
            return json.dumps(extraction)
        return prompt_section(user, "vorlage")

    return LLMClient(FakeProvider(respond))


def _process(
    session: Session, profile: Profile, text: str, fields: dict[str, object]
) -> RuleResult:
    item = InboxItem(source=ItemSource.UPLOAD, raw_content_ref="x", text=text)
    session.add(item)
    session.commit()
    session.refresh(item)
    process_item(session, item, profile, _client(fields))
    return session.exec(select(RuleResult).where(RuleResult.rule_name == "invoice_totals")).one()


def _two_column_pdf() -> bytes:
    """Labels and amounts in separate text blocks, as many real invoice PDFs are laid out."""
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    pdf.multi_cell(0, 6, "Beispiel Lieferant GmbH\nRECHNUNG R-2026-1\nRechnungsdatum 01.10.2026")
    top = pdf.get_y() + 4
    pdf.set_xy(10, top)
    pdf.multi_cell(
        80, 6, "Wartung Geräte\nReinigungsmittel\nNettobetrag\nUmsatzsteuer 19 %\nGesamtbetrag"
    )
    pdf.set_xy(120, top)
    pdf.multi_cell(
        60, 6, "1.000,00 EUR\n362,00 EUR\n1.362,00 EUR\n258,78 EUR\n1.620,78 EUR", align="R"
    )
    return bytes(pdf.output())


def test_pdf_with_labels_separated_from_amounts(session: Session, profile: Profile) -> None:
    text = normalize("rechnung.pdf", _two_column_pdf()).text
    assert "Nettobetrag: " not in text  # the old patterns would have found nothing

    result = _process(
        session,
        profile,
        text,
        _fields(
            betrag="1620.78",
            netto="1362.00",
            umsatzsteuer="258.78",
            steuersatz="19.00",
            positionen=["1000.00", "362.00"],
        ),
    )

    assert result.outcome == RuleOutcome.OK, result.reason


def test_sample_pdf_with_wrong_sum_is_an_error(session: Session, profile: Profile) -> None:
    path = SAMPLES_DIR / "021_rechnung_summe_falsch.pdf"
    text = normalize(path.name, path.read_bytes()).text

    result = _process(
        session,
        profile,
        text,
        _fields(
            betrag="416.50",
            netto="350.00",
            umsatzsteuer="66.50",
            steuersatz="19.00",
            positionen=["200.00", "100.00"],
        ),
    )

    assert result.outcome == RuleOutcome.ERROR
    assert "Positionen ergeben 300.00 EUR" in result.reason


def test_sample_xrechnung(session: Session, profile: Profile) -> None:
    path = SAMPLES_DIR / "023_rechnung_xrechnung.eml"
    text = normalize(path.name, path.read_bytes()).text

    result = _process(
        session,
        profile,
        text,
        _fields(
            e_rechnung=True,
            betrag="297.50",
            netto="250.00",
            umsatzsteuer="47.50",
            positionen=["250.00"],
        ),
    )

    assert result.outcome == RuleOutcome.OK, result.reason


def test_invented_amount_is_not_verifiable(session: Session, profile: Profile) -> None:
    path = SAMPLES_DIR / "019_rechnung_getraenke.pdf"
    text = normalize(path.name, path.read_bytes()).text

    result = _process(
        session,
        profile,
        text,
        _fields(betrag="499.80", netto="420.00", umsatzsteuer="79.80", positionen=["362.00"]),
    )

    assert result.outcome == RuleOutcome.WARNING
    assert "positionen[1] (362.00 EUR)" in result.reason
    assert "nicht prüfbar" in result.reason
    item = session.exec(select(InboxItem)).one()
    assert item.status == ItemStatus.PROCESSED  # a warning alone does not block


def test_detail_view_lists_positions_readably(
    client: TestClient, engine: Engine, profile: Profile
) -> None:
    path = SAMPLES_DIR / "019_rechnung_getraenke.pdf"
    text = normalize(path.name, path.read_bytes()).text
    with Session(engine) as session:
        _process(
            session,
            profile,
            text,
            _fields(
                betrag="499.80",
                netto="420.00",
                umsatzsteuer="79.80",
                positionen=["300.00", "120.00"],
            ),
        )
        item_id = session.exec(select(InboxItem)).one().id

    response = client.get(f"/items/{item_id}")

    assert response.status_code == 200
    assert "300.00, 120.00" in response.text
    assert "Summen plausibel" in response.text
