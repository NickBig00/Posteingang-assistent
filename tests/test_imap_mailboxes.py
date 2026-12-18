"""M15: several mailboxes, excluded mailboxes, mailbox filter and cut-off date."""

from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.inbox import cli
from app.inbox.ingest.imap import (
    DEFAULT_SINCE_DAYS,
    ImapConfig,
    ImapExcludedMailboxError,
    ImapNotConfiguredError,
    exclusion_problem,
    fetch_all_mailboxes,
    fetch_since,
    imap_configs_from_env,
    imap_date,
    mailbox_key,
    report_lines,
)
from app.inbox.models import ImapMailboxState, ImapProcessedUid, InboxItem, ItemSource
from app.inbox.web import MailboxSetup, get_mailbox_setup
from app.main import app
from tests.test_imap import TODAY, FakeImap, _clear_env, _mail

INFO = ImapConfig(host="imap.example.com", user="info@fitdemo.example", password="x", name="info")
FITNESS = ImapConfig(
    host="imap.example.com", user="fitness@fitdemo.example", password="x", name="fitness"
)
RECHNUNG = ImapConfig(
    host="imap.example.com", user="rechnung@fitdemo.example", password="x", name="rechnung"
)


def _servers(**mailboxes: FakeImap):  # noqa: ANN202
    return lambda config: mailboxes[config.name]


def _fetch_all(session: Session, raw_dir: Path, configs: list[ImapConfig], **servers: FakeImap):  # noqa: ANN202
    return fetch_all_mailboxes(
        session, configs, raw_dir, connector=_servers(**servers), today=TODAY
    )


# --- fetch per mailbox and assignment ---


def test_each_mailbox_is_fetched_and_items_carry_the_mailbox(
    session: Session, raw_dir: Path
) -> None:
    servers = {
        "info": FakeImap({"1": _mail("Frage Öffnungszeiten")}),
        "fitness": FakeImap({"1": _mail("Probetraining"), "2": _mail("Kursplan")}),
        "rechnung": FakeImap({"5": _mail("Rechnung 2026-117")}),
    }

    report = _fetch_all(session, raw_dir, [INFO, FITNESS, RECHNUNG], **servers)

    assert report.imported == 4
    items = session.exec(select(InboxItem)).all()
    by_file = {i.filename: i.mailbox for i in items}
    assert by_file == {
        "imap-info-1.eml": "info",
        "imap-fitness-1.eml": "fitness",
        "imap-fitness-2.eml": "fitness",
        "imap-rechnung-5.eml": "rechnung",
    }
    assert {i.source for i in items} == {ItemSource.IMAP}
    assert all(server.logged_out for server in servers.values())


def test_uid_markers_are_kept_per_mailbox(session: Session, raw_dir: Path) -> None:
    info = FakeImap({"1": _mail("A")})
    fitness = FakeImap({"1": _mail("B")})  # same UID, other mailbox
    _fetch_all(session, raw_dir, [INFO, FITNESS], info=info, fitness=fitness)
    fitness.messages["2"] = _mail("C")

    report = _fetch_all(session, raw_dir, [INFO, FITNESS], info=info, fitness=fitness)

    assert [r.summary.imported for r in report.results if r.summary] == [0, 1]
    markers = session.exec(select(ImapProcessedUid)).all()
    assert {m.mailbox for m in markers} == {mailbox_key(INFO), mailbox_key(FITNESS)}
    assert len(markers) == 3


def test_nothing_in_any_mailbox_is_changed(session: Session, raw_dir: Path) -> None:
    servers = {
        "info": FakeImap({"1": _mail("A")}),
        "fitness": FakeImap({"3": _mail("B")}),
        "rechnung": FakeImap({"9": _mail("C")}),
    }
    servers["fitness"].seen.add("3")

    _fetch_all(session, raw_dir, [INFO, FITNESS, RECHNUNG], **servers)
    _fetch_all(session, raw_dir, [INFO, FITNESS, RECHNUNG], **servers)

    for server in servers.values():
        assert server.readonly is True  # EXAMINE
        assert set(server.commands) <= {"SEARCH", "FETCH"}  # no STORE, COPY, MOVE, EXPUNGE
        assert len(server.messages) == 1  # nothing deleted or moved
    assert servers["fitness"].seen == {"3"}
    assert servers["info"].seen == set()


def test_one_failing_mailbox_does_not_stop_the_others(session: Session, raw_dir: Path) -> None:
    servers = {
        "info": FakeImap({}, fail_login=True),
        "fitness": FakeImap({"1": _mail("B")}),
    }

    report = _fetch_all(session, raw_dir, [INFO, FITNESS], **servers)

    assert [r.name for r in report.failed] == ["info"]
    assert report.imported == 1
    lines = report_lines(report)
    assert lines[0].startswith("Info: Anmeldung")
    assert lines[1] == "Fitness: 1 neue E-Mails"


# --- excluded mailboxes ---


@pytest.mark.parametrize(
    "config",
    [
        ImapConfig(host="h", user="physio@fitdemo.example", password="x", name="info"),
        ImapConfig(host="h", user="info@fitdemo.example", password="x", folder="INBOX/Privat"),
        ImapConfig(host="h", user="Persönlich.Erika@fitdemo.example", password="x"),
        ImapConfig(host="h", user="persoenlich@fitdemo.example", password="x"),
        ImapConfig(host="h", user="info@fitdemo.example", password="x", name="physio"),
        ImapConfig(host="h", user="info@fitdemo.example", password="x", name="private"),
        ImapConfig(host="h", user="info@fitdemo.example", password="x", name="personal"),
    ],
)
def test_physio_personal_and_private_mailboxes_are_excluded(config: ImapConfig) -> None:
    problem = exclusion_problem(config)

    assert problem is not None
    assert "ausgeschlossen" in problem
    assert config.user not in problem  # no login in messages


def test_only_approved_role_mailboxes(monkeypatch: pytest.MonkeyPatch) -> None:
    config = ImapConfig(host="h", user="kurse@fitdemo.example", password="x", name="kurse")

    assert "nicht freigegeben" in (exclusion_problem(config) or "")
    for config in (INFO, FITNESS, RECHNUNG):
        assert exclusion_problem(config) is None


def test_domain_with_physio_does_not_exclude_a_role_mailbox() -> None:
    config = ImapConfig(host="h", user="info@fitness-und-physio.example", password="x")

    assert exclusion_problem(config) is None


def _env_mailboxes(monkeypatch: pytest.MonkeyPatch, names: str, **extra: str) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("IMAP_MAILBOXES", names)
    monkeypatch.setenv("IMAP_HOST", "imap.example.com")
    for name in (n.strip().lower() for n in names.split(",") if n.strip()):
        monkeypatch.setenv(f"IMAP_{name.upper()}_USER", f"{name}@fitdemo.example")
        monkeypatch.setenv(f"IMAP_{name.upper()}_PASSWORD", "nicht-echt")
    for key, value in extra.items():
        monkeypatch.setenv(key, value)


def test_several_mailboxes_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _env_mailboxes(
        monkeypatch,
        "Info, fitness,rechnung",
        IMAP_RECHNUNG_HOST="imap.rechnung.example",
        IMAP_RECHNUNG_FOLDER="Eingang",
        IMAP_SINCE="2026-12-01",
        IMAP_FITNESS_SINCE="2026-11-15",
    )

    configs = imap_configs_from_env()

    assert [c.name for c in configs] == ["info", "fitness", "rechnung"]
    assert [c.user for c in configs] == [
        "info@fitdemo.example",
        "fitness@fitdemo.example",
        "rechnung@fitdemo.example",
    ]
    assert [c.host for c in configs] == ["imap.example.com"] * 2 + ["imap.rechnung.example"]
    assert configs[2].folder == "Eingang"
    assert [c.since for c in configs] == [date(2026, 12, 1), date(2026, 11, 15), date(2026, 12, 1)]


def test_excluded_mailbox_stops_the_whole_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    _env_mailboxes(monkeypatch, "info,physio")

    with pytest.raises(ImapExcludedMailboxError, match="physio"):
        imap_configs_from_env()


def test_personal_login_behind_a_role_name_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    _env_mailboxes(monkeypatch, "info", IMAP_INFO_USER="privat.inhaber@fitdemo.example")

    with pytest.raises(ImapExcludedMailboxError) as info:
        imap_configs_from_env()

    assert "privat.inhaber" not in str(info.value)


@pytest.mark.parametrize(
    ("names", "message"),
    [("info,info", "doppelt"), ("in fo", "Kleinbuchstaben"), ("info;fitness", "Kleinbuchstaben")],
)
def test_invalid_mailbox_names(monkeypatch: pytest.MonkeyPatch, names: str, message: str) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("IMAP_MAILBOXES", names)

    with pytest.raises(ImapNotConfiguredError, match=message):
        imap_configs_from_env()


def test_mailbox_needs_its_own_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    _env_mailboxes(monkeypatch, "info,fitness")
    monkeypatch.delenv("IMAP_FITNESS_PASSWORD")
    monkeypatch.setenv("IMAP_PASSWORD", "geteilt")  # shared password is not used

    with pytest.raises(ImapNotConfiguredError, match="IMAP_FITNESS_PASSWORD"):
        imap_configs_from_env()


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("IMAP_SINCE", "1.12.2026", "IMAP_SINCE"),
        ("IMAP_SINCE_DAYS", "dreißig", "IMAP_SINCE_DAYS"),
        ("IMAP_SINCE_DAYS", "-1", "negativ"),
        ("IMAP_INFO_PORT", "abc", "IMAP_PORT"),
    ],
)
def test_invalid_settings(
    monkeypatch: pytest.MonkeyPatch, key: str, value: str, message: str
) -> None:
    _env_mailboxes(monkeypatch, "info", **{key: value})

    with pytest.raises(ImapNotConfiguredError, match=message):
        imap_configs_from_env()


# --- cut-off date for the first fetch ---


def test_imap_date_is_locale_independent() -> None:
    assert imap_date(date(2026, 3, 5)) == "05-Mar-2026"
    assert imap_date(date(2026, 12, 18)) == "18-Dec-2026"


def test_first_fetch_only_takes_recent_mail_by_default(session: Session, raw_dir: Path) -> None:
    cutoff = TODAY - timedelta(days=DEFAULT_SINCE_DAYS)
    server = FakeImap(
        {"1": _mail("alt"), "2": _mail("genau am Stichtag"), "3": _mail("neu")},
        arrived={"1": date(2019, 5, 1), "2": cutoff, "3": TODAY},
    )

    report = _fetch_all(session, raw_dir, [INFO], info=server)

    assert report.imported == 2
    assert server.searched_since == [cutoff]
    assert server.peeked == ["2", "3"]  # the old message is not even downloaded
    state = session.get(ImapMailboxState, mailbox_key(INFO))
    assert state is not None
    assert (state.name, state.since) == ("info", cutoff)


def test_cutoff_is_kept_on_later_runs(session: Session, raw_dir: Path) -> None:
    server = FakeImap({"1": _mail("A")})
    _fetch_all(session, raw_dir, [INFO], info=server)
    first = server.searched_since[0]

    # Two months later the fetch still searches from the first cut-off: nothing is missed.
    later = TODAY + timedelta(days=60)
    fetch_all_mailboxes(session, [INFO], raw_dir, connector=_servers(info=server), today=later)

    assert server.searched_since == [first, first]


def test_explicit_since_wins_and_is_stored(session: Session, raw_dir: Path) -> None:
    explicit = ImapConfig(
        host="imap.example.com",
        user="info@fitdemo.example",
        password="x",
        name="info",
        since=date(2026, 12, 1),
    )
    _fetch_all(session, raw_dir, [INFO], info=FakeImap({}))

    assert fetch_since(session, explicit, mailbox_key(explicit), TODAY) == date(2026, 12, 1)
    # Removing IMAP_SINCE again keeps the date the operator chose last.
    assert fetch_since(session, INFO, mailbox_key(INFO), TODAY) == date(2026, 12, 1)


def test_since_days_zero_means_from_today(session: Session) -> None:
    config = ImapConfig(host="h", user="info@fitdemo.example", password="x", since_days=0)

    assert fetch_since(session, config, mailbox_key(config), TODAY) == TODAY


def test_cutoff_survives_a_changed_uidvalidity(session: Session, raw_dir: Path) -> None:
    server = FakeImap(
        {"1": _mail("alt"), "2": _mail("neu")}, arrived={"1": date(2020, 1, 1), "2": TODAY}
    )
    _fetch_all(session, raw_dir, [INFO], info=server)
    server.uidvalidity = 2002

    report = _fetch_all(session, raw_dir, [INFO], info=server)

    assert report.results[0].summary is not None
    assert report.results[0].summary.duplicates == 1  # only the recent one is seen again
    assert server.peeked == ["2", "2"]


# --- list filter, detail page, web and CLI ---


def _add_item(session: Session, name: str, mailbox: str | None) -> None:
    source = ItemSource.IMAP if mailbox else ItemSource.UPLOAD
    session.add(InboxItem(source=source, raw_content_ref="-", filename=name, mailbox=mailbox))
    session.commit()


@pytest.fixture
def mixed_items(engine: Engine) -> Iterator[None]:
    with Session(engine) as session:
        _add_item(session, "info.eml", "info")
        _add_item(session, "fitness.eml", "fitness")
        _add_item(session, "upload.pdf", None)
    app.dependency_overrides[get_mailbox_setup] = lambda: MailboxSetup(configs=(INFO, RECHNUNG))
    yield


def test_list_shows_the_mailbox_and_filter(client: TestClient, mixed_items: None) -> None:
    page = client.get("/inbox").text

    assert 'data-mailbox="info">Info<' in page
    assert 'data-mailbox="fitness">Fitness<' in page
    assert 'id="mailbox-filter"' in page
    # Configured mailboxes and those that delivered items.
    for name in ("info", "fitness", "rechnung"):
        assert f'<option value="{name}"' in page


def test_filter_by_mailbox(client: TestClient, mixed_items: None) -> None:
    page = client.get("/inbox?mailbox=fitness").text

    assert "fitness.eml" in page
    assert "info.eml" not in page
    assert "upload.pdf" not in page
    assert '<option value="fitness" selected>' in page


def test_filter_combines_with_status_and_ignores_unknown(
    client: TestClient, mixed_items: None
) -> None:
    combined = client.get("/inbox?mailbox=info&status=new").text
    unknown = client.get("/inbox?mailbox=physio").text

    assert "info.eml" in combined
    assert "fitness.eml" not in combined
    assert 'name="status" value="new"' in combined
    assert all(name in unknown for name in ("info.eml", "fitness.eml", "upload.pdf"))


def test_detail_page_names_the_mailbox(client: TestClient, engine: Engine) -> None:
    with Session(engine) as session:
        _add_item(session, "rechnung.eml", "rechnung")
        item_id = session.exec(select(InboxItem.id)).one()

    assert "Postfach Rechnung" in client.get(f"/items/{item_id}").text


def test_web_fetch_reports_each_mailbox(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    servers = {"info": FakeImap({"1": _mail("A")}), "fitness": FakeImap({}, fail_login=True)}
    monkeypatch.setattr("app.inbox.ingest.imap.connect", _servers(**servers))
    app.dependency_overrides[get_mailbox_setup] = lambda: MailboxSetup(configs=(INFO, FITNESS))

    page = client.post("/mail/fetch").text

    assert "Info: 1 neue E-Mails" in page
    assert "Fitness: Anmeldung am Postfach fehlgeschlagen" in page
    assert 'role="alert"' in page


def test_web_shows_a_configuration_error(client: TestClient) -> None:
    app.dependency_overrides[get_mailbox_setup] = lambda: MailboxSetup(
        error="Postfach 'physio' ist ausgeschlossen"
    )

    assert "Postfach abrufen" in client.get("/inbox").text
    assert "ausgeschlossen" in client.post("/mail/fetch").text


def test_cli_fetches_all_mailboxes(
    engine: Engine,
    raw_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    _env_mailboxes(monkeypatch, "info,rechnung")
    servers = {"info": FakeImap({"1": _mail("A")}), "rechnung": FakeImap({"1": _mail("B")})}
    monkeypatch.setattr(cli, "engine", engine)
    monkeypatch.setattr("app.inbox.ingest.imap.connect", _servers(**servers))
    monkeypatch.setenv("STORAGE_DIR", str(raw_dir))

    assert cli.main(["fetch-mail"]) == 0

    out = capsys.readouterr().out
    assert "2 neue E-Mails abgerufen" in out
    assert "- Info: 1 neue E-Mails" in out
    assert "- Rechnung: 1 neue E-Mails" in out


def test_cli_refuses_an_excluded_mailbox(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    _env_mailboxes(monkeypatch, "info,physio")
    monkeypatch.setattr(cli, "engine", engine)

    assert cli.main(["fetch-mail"]) == 1
    assert "ausgeschlossen" in capsys.readouterr().err
