"""Pilot metrics of the social media module (ROADMAP_pilot P7): numbers match the test data."""

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.audit import HUMAN_ACTOR_MODEL
from app.core.config import PROJECT_ROOT
from app.core.images.costs import cost_per_image_eur
from app.core.llm.costs import DEFAULT_COST_PER_CALL_EUR, llm_cost_per_call_eur
from app.core.models import AuditEntry
from app.social.metrics import (
    MonthMetrics,
    format_eur,
    format_hours,
    format_share,
    month_key,
    pilot_metrics,
)
from app.social.models import Briefing, Channel, PostDraft, PostStatus

RATE = 0.02


def at(month: int, day: int, hour: int, minute: int = 0, year: int = 2026) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=UTC)


def audit(
    session: Session,
    when: datetime,
    step: str,
    *,
    model: str = "claude-test",
    output: bool = True,
    error: str | None = None,
    **params: object,
) -> None:
    session.add(
        AuditEntry(
            created_at=when,
            step=step,
            model=model,
            model_params=params,
            input_hash="hash",
            output_hash="hash" if output else None,
            duration_ms=0,
            error=error,
        )
    )


def human(session: Session, when: datetime, step: str, **params: object) -> None:
    audit(session, when, step, model=HUMAN_ACTOR_MODEL, actor="testredaktion", **params)


def llm(
    session: Session, when: datetime, step: str, provider: str = "anthropic", **params: object
) -> None:
    audit(session, when, step, provider=provider, **params)


def image_call(session: Session, when: datetime, cost: float, error: str | None = None) -> None:
    audit(
        session,
        when,
        "social.image_generate",
        model="image-test",
        error=error,
        image_call=True,
        provider="openai",
        cost_estimate_eur=cost,
    )


@pytest.fixture
def pilot_data(session: Session) -> Session:
    """Fictitious pilot activity in November and December 2026 and January 2027."""
    # November: briefing 1 (still stored) with two drafts.
    session.add(
        Briefing(
            id=1,
            created_at=at(11, 3, 9),
            created_by="testredaktion",
            brand_key="demo",
            area="kurse",
            occasion_type="kurs",
            notes="Fiktiver Kurs",
        )
    )
    session.add(
        PostDraft(id=11, briefing_id=1, channel=Channel.INSTAGRAM_POST, created_at=at(11, 3, 9))
    )
    session.add(PostDraft(id=12, briefing_id=1, channel=Channel.FACEBOOK, created_at=at(11, 3, 9)))
    session.commit()
    llm(session, at(11, 3, 9), "social.post_draft", briefing_id=1, draft_id=11, attempt=1)
    llm(session, at(11, 3, 9), "social.post_draft", briefing_id=1, draft_id=12, attempt=1)
    llm(session, at(11, 3, 9, 1), "social.post_draft", briefing_id=1, draft_id=12, attempt=2)
    # Approved unchanged after 2 hours.
    human(session, at(11, 3, 11), "social.review", briefing_id=1, draft_id=11, decision="approved")
    # Edited by hand, approved after 24 hours; reopened and approved again (counts once).
    human(session, at(11, 3, 10), "social.edit", briefing_id=1, draft_id=12)
    human(session, at(11, 4, 9), "social.review", briefing_id=1, draft_id=12, decision="approved")
    human(session, at(11, 5, 9), "social.reopen", briefing_id=1, draft_id=12)
    human(session, at(11, 5, 10), "social.review", briefing_id=1, draft_id=12, decision="approved")
    # Offline provider: counted, free. Connection error (no response): not counted.
    llm(session, at(11, 6, 8), "classify", provider="fake")
    audit(
        session,
        at(11, 6, 9),
        "classify",
        output=False,
        error="nicht erreichbar",
        provider="anthropic",
    )
    image_call(session, at(11, 7, 12), 0.15)
    image_call(session, at(11, 7, 13), 0.15)
    image_call(session, at(11, 7, 14), 0.0, error="Abrechnungslimit erreicht")

    # December (local time): briefing 2 was deleted, only the audit trail is left.
    # 23:30 UTC on 30 November is 00:30 on 1 December in Europe/Berlin.
    llm(session, at(11, 30, 23, 30), "social.post_draft", briefing_id=2, draft_id=21, attempt=1)
    llm(session, at(11, 30, 23, 30), "social.post_draft", briefing_id=2, draft_id=22, attempt=1)
    # A revision of the image does not change the post text …
    human(
        session, at(12, 1, 8), "social.revision_request", briefing_id=2, draft_id=21, target="image"
    )
    human(
        session, at(12, 2, 23, 30), "social.review", briefing_id=2, draft_id=21, decision="approved"
    )
    # … a revision of the post text does.
    human(
        session,
        at(12, 1, 9),
        "social.revision_request",
        briefing_id=2,
        draft_id=22,
        target="post_text",
    )
    human(
        session, at(12, 3, 23, 30), "social.review", briefing_id=2, draft_id=22, decision="approved"
    )
    human(session, at(12, 4, 9), "social.review", briefing_id=2, draft_id=23, decision="rejected")
    image_call(session, at(12, 5, 10), 0.05)

    # January 2027: a stored briefing without any AI step yet.
    session.add(
        Briefing(
            id=3,
            created_at=at(1, 10, 9, year=2027),
            created_by="testredaktion",
            brand_key="demo",
            area="kurse",
            occasion_type="kurs",
            notes="Fiktiv",
        )
    )
    session.commit()
    return session


def by_month(session: Session) -> dict[str, MonthMetrics]:
    return {m.month: m for m in pilot_metrics(session, cost_per_call_eur=RATE)}


def test_months_are_listed_newest_first(pilot_data: Session) -> None:
    assert [m.month for m in pilot_metrics(pilot_data, RATE)] == ["2027-01", "2026-12", "2026-11"]


def test_november_matches_the_test_data(pilot_data: Session) -> None:
    november = by_month(pilot_data)["2026-11"]
    assert (november.briefings, november.drafts) == (1, 2)
    assert (november.approved, november.approved_unchanged) == (2, 1)
    assert november.unchanged_share == pytest.approx(0.5)
    assert november.mean_hours_to_approval == pytest.approx((2 + 24) / 2)
    assert november.image_calls == 2
    assert november.image_cost_eur == pytest.approx(0.30)
    # Three draft calls with the paid provider plus one free call of the fake provider.
    assert november.text_calls == 4
    assert november.text_cost_eur == pytest.approx(3 * RATE)
    assert november.total_cost_eur == pytest.approx(0.30 + 3 * RATE)


def test_december_counts_deleted_briefings_and_local_months(pilot_data: Session) -> None:
    december = by_month(pilot_data)["2026-12"]
    assert (december.briefings, december.drafts) == (1, 2)
    assert (december.approved, december.approved_unchanged) == (2, 1)
    # Draft 21: 1 Dec 23:30 UTC - 30 Nov 23:30 UTC = 48 h; draft 22: 72 h.
    assert december.mean_hours_to_approval == pytest.approx(60)
    assert december.image_calls == 1
    assert december.image_cost_eur == pytest.approx(0.05)
    assert december.text_calls == 2
    assert december.text_cost_eur == pytest.approx(2 * RATE)


def test_stored_briefing_without_audit_counts(pilot_data: Session) -> None:
    january = by_month(pilot_data)["2027-01"]
    assert (january.briefings, january.drafts, january.approved) == (1, 0, 0)
    assert january.unchanged_share is None
    assert january.mean_hours_to_approval is None
    assert january.total_cost_eur == 0


def test_no_activity_gives_no_months(session: Session) -> None:
    assert pilot_metrics(session, RATE) == []


def test_draft_from_table_without_audit_counts(session: Session) -> None:
    session.add(
        Briefing(
            id=5,
            created_at=at(10, 1, 9),
            created_by="testredaktion",
            brand_key="demo",
            area="kurse",
            occasion_type="kurs",
            notes="Fiktiv",
        )
    )
    session.add(
        PostDraft(
            id=51,
            briefing_id=5,
            channel=Channel.FACEBOOK,
            status=PostStatus.NEEDS_MANUAL_REVIEW,
            created_at=at(10, 1, 9),
        )
    )
    session.commit()
    october = by_month(session)["2026-10"]
    assert (october.briefings, october.drafts) == (1, 1)


def test_edit_after_the_first_approval_keeps_it_unchanged(session: Session) -> None:
    llm(session, at(10, 1, 9), "social.post_draft", briefing_id=7, draft_id=71, attempt=1)
    human(session, at(10, 1, 10), "social.review", briefing_id=7, draft_id=71, decision="approved")
    human(session, at(10, 2, 9), "social.reopen", briefing_id=7, draft_id=71)
    human(session, at(10, 2, 10), "social.edit", briefing_id=7, draft_id=71)
    human(session, at(10, 2, 11), "social.review", briefing_id=7, draft_id=71, decision="approved")
    session.commit()
    october = by_month(session)["2026-10"]
    assert (october.approved, october.approved_unchanged) == (1, 1)
    assert october.mean_hours_to_approval == pytest.approx(1)


def test_month_key_uses_local_time() -> None:
    assert month_key(at(11, 30, 22, 59)) == "2026-11"
    assert month_key(at(11, 30, 23, 0)) == "2026-12"
    assert month_key(datetime(2026, 7, 31, 22, 30)) == "2026-08"  # naive = UTC, summer time


def test_formatting() -> None:
    assert format_eur(1234.5) == "1.234,50 €"
    assert format_eur(0.06) == "0,06 €"
    assert format_share(0.5) == "50 %"
    assert format_share(None) == "–"
    assert format_hours(13) == "13,0 Std."
    assert format_hours(60) == "2,5 Tage"
    assert format_hours(None) == "–"


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, DEFAULT_COST_PER_CALL_EUR), ("0,03", 0.03), ("0.2", 0.2), ("abc", 0.01), ("-1", 0.01)],
)
def test_llm_cost_per_call(
    monkeypatch: pytest.MonkeyPatch, raw: str | None, expected: float
) -> None:
    if raw is None:
        monkeypatch.delenv("LLM_COST_PER_CALL_EUR", raising=False)
    else:
        monkeypatch.setenv("LLM_COST_PER_CALL_EUR", raw)
    assert llm_cost_per_call_eur() == pytest.approx(expected)


def test_image_cost_estimate_moved_to_core(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("IMAGE_COST_PER_IMAGE_EUR", "0,08")
    assert cost_per_image_eur() == pytest.approx(0.08)
    monkeypatch.delenv("IMAGE_COST_PER_IMAGE_EUR")
    assert cost_per_image_eur() == pytest.approx(0.05)


def test_admin_sees_the_metrics_page(
    client: TestClient, pilot_data: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_COST_PER_CALL_EUR", "0.02")
    response = client.get("/social/metrics")
    assert response.status_code == 200
    html = response.text
    assert 'href="/social/metrics"' in html  # navigation entry
    assert html.index('data-month="2027-01"') < html.index('data-month="2026-12"')
    november = html[html.index('data-month="2026-11"') :]
    november = november[: november.index("</tr>")]
    assert '<td class="text-right tabular-nums" data-briefings>1</td>' in november
    assert "50 %" in november
    assert "13,0 Std." in november
    assert "0,36 €" in november
    assert "0,02 € je Aufruf" in html


def test_metrics_page_without_data(client: TestClient) -> None:
    html = client.get("/social/metrics").text
    assert "data-empty" in html


def test_editor_has_no_access_to_the_metrics(editor_client: TestClient) -> None:
    assert 'href="/social/metrics"' not in editor_client.get("/social").text
    response = editor_client.get("/social/metrics")
    assert response.status_code == 403
    assert "Administration vorbehalten" in response.text


def test_metrics_need_a_login(anonymous_client: TestClient) -> None:
    response = anonymous_client.get("/social/metrics", follow_redirects=False)
    assert response.status_code in (302, 303)


def test_settings_show_the_cost_estimates(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LLM_COST_PER_CALL_EUR", "0.015")
    monkeypatch.setenv("IMAGE_COST_PER_IMAGE_EUR", "0.04")
    html = client.get("/settings").text
    assert "0,015 € je Aufruf" in html
    assert "0,040 € je Bild" in html
    assert "LLM_COST_PER_CALL_EUR" in html


def test_cost_documentation_covers_limit_brake_and_metrics() -> None:
    guide = (PROJECT_ROOT / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    section = guide[guide.index("## Kosten und Pilot-Kennzahlen") :]
    section = section[: section.index("\n## ", 1)]
    assert "Ausgabenlimit beim KI-Anbieter" in section
    for variable in (
        "IMAGE_GENERATION_ENABLED",
        "IMAGE_MAX_PER_POST",
        "IMAGE_MAX_PER_DAY",
        "IMAGE_VARIANTS",
        "IMAGE_COST_PER_IMAGE_EUR",
        "LLM_COST_PER_CALL_EUR",
    ):
        assert f"`{variable}`" in section, variable
    assert "/social/metrics" in section
    example = (PROJECT_ROOT / ".env.production.example").read_text(encoding="utf-8")
    assert "LLM_COST_PER_CALL_EUR=0.01" in example
