import imaplib
from collections.abc import Iterator
from datetime import date
from email.message import EmailMessage
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.inbox import cli
from app.inbox.ingest.imap import (
    IMAP_TIMEOUT_SECONDS,
    ImapConfig,
    ImapFetchError,
    ImapNotConfiguredError,
    connect,
    fetch_new_mail,
    imap_configs_from_env,
    mailbox_key,
)
from app.inbox.ingest.service import MAX_UPLOAD_BYTES
from app.inbox.models import ImapProcessedUid, InboxItem, ItemSource
from app.inbox.web import MailboxSetup, get_mailbox_setup
from app.main import app

CONFIG = ImapConfig(host="imap.example.com", user="test@example.com", password="nicht-echt")
TODAY = date(2026, 12, 18)
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _mail(subject: str, body: str = "Hallo Studio") -> bytes:
    message = EmailMessage()
    message["From"] = "Fiktiv Person <fiktiv@example.com>"
    message["To"] = "info@fitdemo.example.com"
    message["Subject"] = subject
    message.set_content(body)
    return message.as_bytes()


class FakeImap:
    """In-memory stand-in for an IMAP server (UID commands only).

    Records every command; any command that could change the mailbox fails the test.
    """

    def __init__(
        self,
        messages: dict[str, bytes],
        *,
        fail_login: bool = False,
        uidvalidity: int | None = 1001,
        arrived: dict[str, date] | None = None,
    ) -> None:
        self.messages = messages
        # Internal (arrival) date per UID; default: newer than any cut-off date.
        self.arrived = arrived or {}
        self.searched_since: list[date] = []
        self.seen: set[str] = set()
        self.fail_login = fail_login
        self.uidvalidity = uidvalidity
        self.logged_in_with: tuple[str, str] | None = None
        self.selected: str | None = None
        self.readonly: bool | None = None
        self.logged_out = False
        self.peeked: list[str] = []
        self.commands: list[str] = []

    def login(self, user: str, password: str) -> object:
        if self.fail_login:
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")
        self.logged_in_with = (user, password)
        return ("OK", [b"Logged in"])

    def select(self, mailbox: str = "INBOX", readonly: bool = False) -> tuple[str, list]:
        self.selected = mailbox
        self.readonly = readonly
        return ("OK", [str(len(self.messages)).encode()]) if mailbox == "INBOX" else ("NO", [])

    def response(self, code: str) -> tuple[str, list]:
        assert code == "UIDVALIDITY"
        value = None if self.uidvalidity is None else str(self.uidvalidity).encode()
        return code, [value]

    def uid(self, command: str, *args: str | None) -> tuple[str, list]:
        self.commands.append(command)
        if command == "SEARCH":
            charset, key, raw_date = args
            assert (charset, key) == (None, "SINCE")
            day, month, year = str(raw_date).split("-")
            since = date(int(year), _MONTHS.index(month) + 1, int(day))
            self.searched_since.append(since)
            uids = [u for u in self.messages if self.arrived.get(u, date.max) >= since]
            return "OK", [" ".join(uids).encode()]
        if command == "FETCH":
            uid, spec = args
            assert spec == "(BODY.PEEK[])"  # never marks as read implicitly
            self.peeked.append(str(uid))
            return "OK", [(f"{uid} (UID {uid} BODY[] {{}}".encode(), self.messages[str(uid)]), b")"]
        raise AssertionError(f"command {command} would change the mailbox")

    def logout(self) -> object:
        self.logged_out = True
        return ("BYE", [])


def _fetch(session: Session, server: FakeImap, raw_dir: Path, config: ImapConfig = CONFIG):  # noqa: ANN202
    return fetch_new_mail(session, config, raw_dir, connector=lambda _config: server, today=TODAY)


def test_new_mails_appear_in_inbox(session: Session, raw_dir: Path) -> None:
    server = FakeImap({"1": _mail("Kündigung"), "2": _mail("Probetraining")})

    summary = _fetch(session, server, raw_dir)

    items = session.exec(select(InboxItem)).all()
    assert summary.imported == 2
    assert {i.source for i in items} == {ItemSource.IMAP}
    assert {i.filename for i in items} == {"imap-info-1.eml", "imap-info-2.eml"}
    assert all(i.text and "Hallo Studio" in i.text for i in items)
    assert server.logged_in_with == ("test@example.com", "nicht-echt")
    assert server.logged_out


def test_second_run_imports_nothing(session: Session, raw_dir: Path) -> None:
    server = FakeImap({"1": _mail("A")})
    _fetch(session, server, raw_dir)

    summary = _fetch(session, server, raw_dir)

    assert summary.imported == 0
    assert len(session.exec(select(InboxItem)).all()) == 1


def test_mail_already_in_inbox_counts_as_duplicate(session: Session, raw_dir: Path) -> None:
    content = _mail("Doppelt")
    _fetch(session, FakeImap({"1": content}), raw_dir)

    summary = _fetch(session, FakeImap({"7": content}), raw_dir)

    assert summary.duplicates == 1
    assert len(session.exec(select(InboxItem)).all()) == 1


def test_oversized_mail_is_skipped_and_not_downloaded_again(
    session: Session, raw_dir: Path
) -> None:
    server = FakeImap({"1": b"X" * (MAX_UPLOAD_BYTES + 1)})

    summary = _fetch(session, server, raw_dir)
    again = _fetch(session, server, raw_dir)

    assert summary.skipped == 1
    assert again.skipped == 0
    assert server.peeked == ["1"]
    assert session.exec(select(InboxItem)).all() == []


def test_login_failure(session: Session, raw_dir: Path) -> None:
    with pytest.raises(ImapFetchError, match="Anmeldung") as info:
        _fetch(session, FakeImap({}, fail_login=True), raw_dir)

    assert "nicht-echt" not in str(info.value)


def test_unknown_folder(session: Session, raw_dir: Path) -> None:
    config = ImapConfig(host="h", user="u", password="p", folder="Gibtsnicht")

    with pytest.raises(ImapFetchError, match="Gibtsnicht"):
        _fetch(session, FakeImap({}), raw_dir, config)


def test_connection_lost_during_fetch(session: Session, raw_dir: Path) -> None:
    class DroppingImap(FakeImap):
        def uid(self, command: str, *args: str | None) -> tuple[str, list]:
            if command == "FETCH":
                raise TimeoutError("timed out")
            return super().uid(command, *args)

    server = DroppingImap({"1": _mail("A")})

    with pytest.raises(ImapFetchError, match="TimeoutError"):
        _fetch(session, server, raw_dir)

    assert server.logged_out
    assert session.exec(select(ImapProcessedUid)).all() == []


# --- M14: the original mailbox stays unchanged ---


def test_fetch_never_changes_the_mailbox(session: Session, raw_dir: Path) -> None:
    server = FakeImap({"1": _mail("A"), "2": _mail("B")})

    _fetch(session, server, raw_dir)

    assert server.readonly is True  # EXAMINE: the server refuses any change
    assert set(server.commands) == {"SEARCH", "FETCH"}  # no STORE, COPY, MOVE, EXPUNGE
    assert server.peeked == ["1", "2"]
    assert server.seen == set()


def test_mails_already_read_by_the_user_are_fetched(session: Session, raw_dir: Path) -> None:
    server = FakeImap({"1": _mail("schon gelesen"), "2": _mail("ungelesen")})
    server.seen.add("1")

    summary = _fetch(session, server, raw_dir)

    assert summary.imported == 2
    assert server.seen == {"1"}  # read status as the user left it


def test_processed_uid_is_not_imported_again_and_new_uids_arrive(
    session: Session, raw_dir: Path
) -> None:
    server = FakeImap({"1": _mail("A"), "2": _mail("B")})
    _fetch(session, server, raw_dir)
    server.messages["3"] = _mail("C")

    summary = _fetch(session, server, raw_dir)

    assert (summary.imported, summary.duplicates) == (1, 0)
    assert server.peeked == ["1", "2", "3"]
    assert len(session.exec(select(InboxItem)).all()) == 3


def test_uids_are_processed_in_ascending_order(session: Session, raw_dir: Path) -> None:
    server = FakeImap({"10": _mail("A"), "9": _mail("B"), "100": _mail("C")})

    _fetch(session, server, raw_dir)

    assert server.peeked == ["9", "10", "100"]


def test_deleted_item_is_not_fetched_again(session: Session, raw_dir: Path) -> None:
    # After deletion (retention or by hand) the content hash is gone; the UID marker stays.
    server = FakeImap({"1": _mail("A")})
    _fetch(session, server, raw_dir)
    session.delete(session.exec(select(InboxItem)).one())
    session.commit()

    summary = _fetch(session, server, raw_dir)

    assert summary.imported == 0
    assert session.exec(select(InboxItem)).all() == []


def test_changed_uidvalidity_relies_on_the_content_hash(session: Session, raw_dir: Path) -> None:
    server = FakeImap({"1": _mail("A"), "2": _mail("B")})
    _fetch(session, server, raw_dir)
    server.uidvalidity = 2002  # server renumbered the folder

    summary = _fetch(session, server, raw_dir)

    assert (summary.imported, summary.duplicates) == (0, 2)
    assert len(session.exec(select(InboxItem)).all()) == 2
    assert _fetch(session, server, raw_dir).duplicates == 0  # remembered for the new validity


def test_failed_fetch_is_retried_on_the_next_run(session: Session, raw_dir: Path) -> None:
    class FlakyImap(FakeImap):
        failures = 1

        def uid(self, command: str, *args: str | None) -> tuple[str, list]:
            if command == "FETCH" and self.failures:
                self.failures -= 1
                return "NO", []
            return super().uid(command, *args)

    server = FlakyImap({"1": _mail("A")})

    assert _fetch(session, server, raw_dir).skipped == 1
    assert _fetch(session, server, raw_dir).imported == 1


def test_missing_uidvalidity_is_refused(session: Session, raw_dir: Path) -> None:
    server = FakeImap({"1": _mail("A")}, uidvalidity=None)

    with pytest.raises(ImapFetchError, match="UIDVALIDITY"):
        _fetch(session, server, raw_dir)

    assert server.peeked == []
    assert server.logged_out


def test_uids_are_remembered_per_mailbox(session: Session, raw_dir: Path) -> None:
    other = ImapConfig(host="imap.example.com", user="rechnung@example.com", password="x")
    _fetch(session, FakeImap({"1": _mail("A")}), raw_dir)

    summary = _fetch(session, FakeImap({"1": _mail("anderes Postfach")}), raw_dir, other)

    assert summary.imported == 1
    assert len(session.exec(select(ImapProcessedUid)).all()) == 2


def test_mailbox_key_is_stable_and_contains_no_login() -> None:
    key = mailbox_key(CONFIG)

    assert key == mailbox_key(
        ImapConfig(host="IMAP.example.com", user="TEST@example.com", password="y")
    )
    assert key != mailbox_key(
        ImapConfig(host="imap.example.com", user="test@example.com", password="y", folder="Archiv")
    )
    assert "example" not in key
    assert len(key) == 64


@pytest.mark.parametrize(("use_ssl", "cls"), [(True, "IMAP4_SSL"), (False, "IMAP4")])
def test_connect_sets_socket_timeout(
    monkeypatch: pytest.MonkeyPatch, use_ssl: bool, cls: str
) -> None:
    calls: list[dict[str, object]] = []
    monkeypatch.setattr(imaplib, cls, lambda *args, **kwargs: calls.append(kwargs) or "client")
    config = ImapConfig(host="h", user="u", password="p", use_ssl=use_ssl)

    assert connect(config) == "client"
    assert calls[0]["timeout"] == IMAP_TIMEOUT_SECONDS


# --- configuration ---


def _clear_env(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    for key in list(os.environ):
        if key.startswith("IMAP_"):
            monkeypatch.delenv(key, raising=False)


def test_config_absent(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)

    assert imap_configs_from_env() == []


def test_config_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("IMAP_USER", "demo@example.com")
    monkeypatch.setenv("IMAP_PASSWORD", "geheim")
    monkeypatch.setenv("IMAP_PORT", "143")
    monkeypatch.setenv("IMAP_SSL", "false")

    [config] = imap_configs_from_env()

    assert (config.port, config.use_ssl, config.folder) == (143, False, "INBOX")
    assert config.name == "info"  # single mailbox of M11
    assert (config.since, config.since_days) == (None, 30)
    assert "geheim" not in repr(config)
    assert "demo@example.com" not in repr(config)


def test_incomplete_config(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setenv("IMAP_HOST", "imap.example.com")

    with pytest.raises(ImapNotConfiguredError):
        imap_configs_from_env()


# --- web and CLI ---


@pytest.fixture
def imap_server(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeImap]:
    server = FakeImap({"1": _mail("Kündigung M-10001")})
    monkeypatch.setattr("app.inbox.ingest.imap.connect", lambda _config: server)
    app.dependency_overrides[get_mailbox_setup] = lambda: MailboxSetup(configs=(CONFIG,))
    yield server


def test_fetch_button_and_endpoint(
    client: TestClient, engine: Engine, imap_server: FakeImap
) -> None:
    assert "Postfach abrufen" in client.get("/inbox").text

    response = client.post("/mail/fetch")

    assert "Info: 1 neue E-Mails" in response.text
    assert "imap-info-1.eml" in response.text
    with Session(engine) as session:
        assert session.exec(select(InboxItem)).one().source == ItemSource.IMAP


def test_fetch_without_configuration(client: TestClient) -> None:
    app.dependency_overrides[get_mailbox_setup] = lambda: MailboxSetup()

    assert "Postfach abrufen" not in client.get("/inbox").text
    assert "Kein IMAP-Postfach konfiguriert" in client.post("/mail/fetch").text


def test_cli_fetch_mail(
    engine: Engine,
    raw_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    _clear_env(monkeypatch)
    server = FakeImap({"1": _mail("A"), "2": _mail("B")})
    monkeypatch.setattr(cli, "engine", engine)
    monkeypatch.setattr("app.inbox.ingest.imap.connect", lambda _config: server)
    monkeypatch.setenv("STORAGE_DIR", str(raw_dir))
    monkeypatch.setenv("IMAP_HOST", "imap.example.com")
    monkeypatch.setenv("IMAP_USER", "demo@example.com")
    monkeypatch.setenv("IMAP_PASSWORD", "geheim")

    assert cli.main(["fetch-mail"]) == 0

    out = capsys.readouterr().out
    assert "2 neue E-Mails abgerufen" in out
    assert "- Info: 2 neue E-Mails" in out


def test_cli_fetch_mail_not_configured(
    engine: Engine, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    _clear_env(monkeypatch)
    monkeypatch.setattr(cli, "engine", engine)

    assert cli.main(["fetch-mail"]) == 1
    assert "Kein IMAP-Postfach" in capsys.readouterr().out
