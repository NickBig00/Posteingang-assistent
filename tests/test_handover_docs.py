"""Handover documents of the pilot (ROADMAP_pilot P8): smoke test and quick guide."""

import re
from pathlib import Path

import pytest

from app.core.config import PROJECT_ROOT
from app.social.flow import TAB_SYMBOLS
from app.social.models import PostStatus

DOCS = PROJECT_ROOT / "docs"
SMOKETEST = (DOCS / "SMOKETEST.md").read_text(encoding="utf-8")
GUIDE = (DOCS / "KURZANLEITUNG_SOCIAL.md").read_text(encoding="utf-8")
DEPLOYMENT = (DOCS / "DEPLOYMENT.md").read_text(encoding="utf-8")
UI_SOURCES = "\n".join(
    path.read_text(encoding="utf-8")
    for pattern in ("app/**/*.html", "app/**/*.py")
    for path in PROJECT_ROOT.glob(pattern)
)


def section(text: str, heading: str) -> str:
    start = text.index(heading)
    following = re.search(r"^#{1,2} ", text[start + len(heading) :], flags=re.M)
    return text[start : start + len(heading) + following.start()] if following else text[start:]


@pytest.mark.parametrize(
    "area", ["Login", "Briefing", "Entwurf", "Bild", "Freigabe", "Kalender", "Backup"]
)
def test_smoke_test_covers_each_area_with_checkboxes(area: str) -> None:
    heading = re.search(rf"^## \d+\. {area}\b.*$", SMOKETEST, flags=re.M)
    assert heading, area
    assert section(SMOKETEST, heading.group(0)).count("- [ ]") >= 3, area


def test_smoke_test_uses_only_fictitious_data_and_cleans_up() -> None:
    assert "Nur Testdaten" in SMOKETEST
    assert "Briefing löschen" in SMOKETEST
    assert "**Nicht** wirklich auf der Plattform einplanen" in SMOKETEST
    assert "## Protokoll" in SMOKETEST


def test_deployment_guide_points_to_smoke_test_and_guide() -> None:
    assert "(SMOKETEST.md)" in DEPLOYMENT
    assert "(KURZANLEITUNG_SOCIAL.md)" in DEPLOYMENT


@pytest.mark.parametrize(
    "heading",
    [
        "## 1. Briefing anlegen",
        "## 2. Text prüfen und bearbeiten",
        "## 3. Bild wählen",
        "## 4. Prüfhinweise klären und freigeben",
        "## 5. In Instagram bzw. Facebook einplanen",
        "## 6. Status setzen",
        "## KI-Kompetenz",
        "### Was das System kann",
        "### Was das System nicht kann",
        "### Worauf Sie bei Prüfhinweisen achten",
    ],
)
def test_quick_guide_has_all_parts(heading: str) -> None:
    assert re.search(rf"^{re.escape(heading)}", GUIDE, flags=re.M), heading


def test_quick_guide_plans_in_the_platform_not_in_the_business_suite() -> None:
    planning = section(GUIDE, "## 5. In Instagram bzw. Facebook einplanen")
    assert "Planungsfunktion der Plattform" in planning
    assert "Meta Business Suite wird nicht genutzt" in planning
    assert "Als „eingeplant (extern)“ markieren" in planning


@pytest.mark.parametrize(
    "label",
    [
        "Neues Briefing",
        "Entwürfe erstellen",
        "Anders formulieren …",
        "Welches Bild?",
        "Personen zu sehen?",
        "Einwilligung liegt vor",
        "Bilder erzeugen",
        "Text aufs Bild?",
        "Ohne Bild posten",
        "Noch offen",
        "Freigeben",
        "Bestätigen",
        "Verwerfen",
        "Freigabe zurückziehen (verwerfen)",
        "Wieder öffnen",
        "Text kopieren",
        "Bild herunterladen",
        "Planen",
        "Verschieben",
        "Als „eingeplant (extern)“ markieren",
        "Als veröffentlicht markieren",
        "Aus Kalender nehmen",
        "Briefing löschen",
        "Kalender als .ics",
        "KI-Vorschlag",
        "von Mensch bearbeitet",
        "Manuelle Bearbeitung",
        "KI-generiert",
        "Benutzername oder Passwort ist falsch.",
    ],
)
def test_labels_named_in_the_documents_exist_in_the_app(label: str) -> None:
    assert label in GUIDE or label in SMOKETEST, label
    assert label in UI_SOURCES, label


def test_status_symbols_match_the_app() -> None:
    table = section(GUIDE, "## 6. Status setzen")
    for status in (PostStatus.APPROVED, PostStatus.SCHEDULED, PostStatus.PUBLISHED):
        symbol, _tone = TAB_SYMBOLS[status]
        assert f"| {symbol} |" in table, status


def test_documents_contain_no_contact_data() -> None:
    for text in (SMOKETEST, GUIDE):
        assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.]+", text)
        assert not re.search(r"\+?\d[\d /-]{7,}\d", text)


def test_documents_exist_where_the_roadmap_says() -> None:
    roadmap = (DOCS / "ROADMAP_pilot.md").read_text(encoding="utf-8")
    assert "docs/KURZANLEITUNG_SOCIAL.md" in roadmap
    assert Path(DOCS / "KURZANLEITUNG_SOCIAL.md").is_file()
