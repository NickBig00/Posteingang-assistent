"""M16: sign-in to Microsoft 365 mailboxes via OAuth (client credentials, XOAUTH2).

Entra ID is never called: the token endpoint is a stub.
"""

import imaplib
import logging
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from app.inbox import cli
from app.inbox.ingest import m365
from app.inbox.ingest.imap import (
    AUTH_M365,
    ImapConfig,
    ImapExcludedMailboxError,
    ImapFetchError,
    ImapNotConfiguredError,
    fetch_all_mailboxes,
    fetch_new_mail,
    imap_configs_from_env,
)
from app.inbox.ingest.m365 import (
    IMAP_SCOPE,
    M365_IMAP_HOST,
    TOKEN_RENEW_BEFORE_SECONDS,
    M365Credentials,
    M365NotConfiguredError,
    M365TokenError,
    M365TokenProvider,
    m365_credentials_from_env,
    xoauth2_response,
)
from app.inbox.models import InboxItem
from tests.test_imap import TODAY, FakeImap, _clear_env, _mail
from tests.test_imap_mailboxes import FITNESS

TENANT = "00000000-0000-4000-8000-000000000001"
CLIENT = "00000000-0000-4000-8000-000000000002"
SECRET = "fiktives-geheimnis"
TOKEN = "fiktives-zugriffstoken"
CREDENTIALS = M365Credentials(tenant_id=TENANT, client_id=CLIENT, client_secret=SECRET)

M365_INFO = ImapConfig(
    host=M365_IMAP_HOST, user="info@fitdemo.example", password="", name="info", auth=AUTH_M365
)


class FakeM365Imap(FakeImap):
    """Fake server that accepts only XOAUTH2 with the expected token."""

    def __init__(self, messages: dict[str, bytes], *, accepted_token: str = TOKEN) -> None:
        super().__init__(messages)
        self.accepted_token = accepted_token
        self.auth_responses: list[bytes] = []

    def login(self, user: str, password: str) -> object:
        raise AssertionError("no password login at Microsoft 365")

    def authenticate(self, mechanism: str, authobject: Callable[[bytes], bytes]) -> object:
        assert mechanism == "XOAUTH2"
        response = authobject(b"")
        self.auth_responses.append(response)
        if f"auth=Bearer {self.accepted_token}".encode() not in response:
            raise imaplib.IMAP4.error("AUTHENTICATE failed")
        return ("OK", [b"AUTHENTICATE completed"])


class TokenEndpoint:
    """Stub of the Entra ID token endpoint."""

    def __init__(self, responses: list[tuple[int, dict[str, object]]] | None = None) -> None:
        self.responses = responses or [(200, {"access_token": TOKEN, "expires_in": 3599})]
        self.calls: list[tuple[str, dict[str, str], float]] = []

    def __call__(self, url: str, form: dict[str, str], timeout: float) -> tuple[int, dict]:
        self.calls.append((url, form, timeout))
        return self.responses[min(len(self.calls), len(self.responses)) - 1]


@pytest.fixture(autouse=True)
def _no_shared_providers() -> Iterator[None]:
    m365._providers.clear()
    yield
    m365._providers.clear()


def _clear_m365_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_env(monkeypatch)
    for key in ("M365_TENANT_ID", "M365_CLIENT_ID", "M365_CLIENT_SECRET"):
        monkeypatch.delenv(key, raising=False)


def _set_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("M365_TENANT_ID", TENANT)
    monkeypatch.setenv("M365_CLIENT_ID", CLIENT)
    monkeypatch.setenv("M365_CLIENT_SECRET", SECRET)


# --- credentials ---


def test_credentials_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)

    credentials = m365_credentials_from_env()

    assert credentials == CREDENTIALS
    assert credentials.token_url == (
        f"https://login.microsoftonline.com/{TENANT}/oauth2/v2.0/token"
    )
    assert SECRET not in repr(credentials)
    assert CLIENT not in repr(credentials)


@pytest.mark.parametrize("missing", ["M365_TENANT_ID", "M365_CLIENT_ID", "M365_CLIENT_SECRET"])
def test_credentials_incomplete(monkeypatch: pytest.MonkeyPatch, missing: str) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)
    monkeypatch.delenv(missing)

    with pytest.raises(M365NotConfiguredError, match="müssen gesetzt sein"):
        m365_credentials_from_env()


@pytest.mark.parametrize(
    "tenant", ["common", "organizations", "fitdemo.example", f"{TENANT}/../evil", " "]
)
def test_tenant_must_be_a_guid(monkeypatch: pytest.MonkeyPatch, tenant: str) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)
    monkeypatch.setenv("M365_TENANT_ID", tenant)

    with pytest.raises(M365NotConfiguredError):
        m365_credentials_from_env()


def test_client_id_must_be_a_guid(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)
    monkeypatch.setenv("M365_CLIENT_ID", "meine-app")

    with pytest.raises(M365NotConfiguredError, match="GUID"):
        m365_credentials_from_env()


# --- token ---


def test_token_request_uses_client_credentials() -> None:
    endpoint = TokenEndpoint()

    assert M365TokenProvider(CREDENTIALS, post=endpoint).token() == TOKEN

    [(url, form, timeout)] = endpoint.calls
    assert url == CREDENTIALS.token_url
    assert form == {
        "grant_type": "client_credentials",
        "client_id": CLIENT,
        "client_secret": SECRET,
        "scope": IMAP_SCOPE,
    }
    assert IMAP_SCOPE == "https://outlook.office365.com/.default"
    assert timeout > 0


def test_token_is_cached_until_shortly_before_expiry() -> None:
    now = [1000.0]
    endpoint = TokenEndpoint(
        [
            (200, {"access_token": "erstes", "expires_in": 3600}),
            (200, {"access_token": "zweites", "expires_in": 3600}),
        ]
    )
    provider = M365TokenProvider(CREDENTIALS, post=endpoint, clock=lambda: now[0])

    assert provider.token() == "erstes"
    now[0] += 3600 - TOKEN_RENEW_BEFORE_SECONDS - 1
    assert provider.token() == "erstes"
    assert len(endpoint.calls) == 1

    now[0] += 1
    assert provider.token() == "zweites"
    assert len(endpoint.calls) == 2


def test_token_without_lifetime_is_not_reused() -> None:
    endpoint = TokenEndpoint([(200, {"access_token": TOKEN})])
    provider = M365TokenProvider(CREDENTIALS, post=endpoint)

    provider.token()
    provider.token()

    assert len(endpoint.calls) == 2


def test_rejected_sign_in_names_only_the_error_code() -> None:
    endpoint = TokenEndpoint(
        [
            (
                401,
                {
                    "error": "invalid_client",
                    "error_description": f"AADSTS7000215: Invalid secret for app {CLIENT}",
                },
            )
        ]
    )

    with pytest.raises(M365TokenError) as info:
        M365TokenProvider(CREDENTIALS, post=endpoint).token()

    assert "invalid_client" in str(info.value)
    assert CLIENT not in str(info.value)
    assert "AADSTS" not in str(info.value)


@pytest.mark.parametrize(
    "response",
    [
        (200, {}),
        (200, {"access_token": ""}),
        (500, {"error": "Server kaputt <script>"}),
        (400, {"error": 42}),
    ],
)
def test_unusable_token_response(response: tuple[int, dict]) -> None:
    with pytest.raises(M365TokenError, match="lehnt die Anmeldung ab"):
        M365TokenProvider(CREDENTIALS, post=TokenEndpoint([response])).token()


def test_unreachable_token_endpoint() -> None:
    def offline(url: str, form: dict[str, str], timeout: float) -> tuple[int, dict]:
        raise OSError("network unreachable")

    with pytest.raises(M365TokenError, match="nicht erreichbar"):
        M365TokenProvider(CREDENTIALS, post=offline).token()


def test_token_is_not_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    provider = M365TokenProvider(CREDENTIALS, post=TokenEndpoint())

    provider.token()

    assert TOKEN not in caplog.text
    assert SECRET not in caplog.text
    assert TOKEN not in repr(provider)
    assert SECRET not in repr(provider)


def test_shared_provider_reuses_the_token() -> None:
    assert m365.shared_token_provider(CREDENTIALS) is m365.shared_token_provider(CREDENTIALS)


def test_xoauth2_response_format() -> None:
    assert xoauth2_response("info@fitdemo.example", "abc") == (
        b"user=info@fitdemo.example\x01auth=Bearer abc\x01\x01"
    )


# --- configuration ---


def test_single_mailbox_with_m365(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)
    monkeypatch.setenv("IMAP_AUTH", "m365")
    monkeypatch.setenv("IMAP_USER", "info@fitdemo.example")

    [config] = imap_configs_from_env()

    assert (config.name, config.auth, config.host, config.port) == (
        "info",
        AUTH_M365,
        M365_IMAP_HOST,
        993,
    )
    assert config.use_ssl
    assert config.password == ""
    assert "info@fitdemo.example" not in repr(config)


def test_several_mailboxes_mixed_sign_in(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)
    monkeypatch.setenv("IMAP_MAILBOXES", "info,rechnung")
    monkeypatch.setenv("IMAP_INFO_AUTH", "m365")
    monkeypatch.setenv("IMAP_INFO_USER", "info@fitdemo.example")
    monkeypatch.setenv("IMAP_RECHNUNG_HOST", "imap.example.com")
    monkeypatch.setenv("IMAP_RECHNUNG_USER", "rechnung@fitdemo.example")
    monkeypatch.setenv("IMAP_RECHNUNG_PASSWORD", "x")

    info, rechnung = imap_configs_from_env()

    assert (info.auth, info.host) == ("m365", M365_IMAP_HOST)
    assert (rechnung.auth, rechnung.host) == ("password", "imap.example.com")


def test_shared_m365_setting_needs_no_password(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)
    monkeypatch.setenv("IMAP_MAILBOXES", "info,fitness,rechnung")
    monkeypatch.setenv("IMAP_AUTH", "m365")
    for name in ("info", "fitness", "rechnung"):
        monkeypatch.setenv(f"IMAP_{name.upper()}_USER", f"{name}@fitdemo.example")

    configs = imap_configs_from_env()

    assert [c.auth for c in configs] == ["m365"] * 3


@pytest.mark.parametrize("host", ["imap.example.com", "outlook.office365.com.evil.example"])
def test_m365_token_only_goes_to_microsoft(monkeypatch: pytest.MonkeyPatch, host: str) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)
    monkeypatch.setenv("IMAP_AUTH", "m365")
    monkeypatch.setenv("IMAP_HOST", host)
    monkeypatch.setenv("IMAP_USER", "info@fitdemo.example")

    with pytest.raises(ImapNotConfiguredError, match="nur der Host"):
        imap_configs_from_env()


def test_m365_requires_ssl(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)
    monkeypatch.setenv("IMAP_AUTH", "m365")
    monkeypatch.setenv("IMAP_USER", "info@fitdemo.example")
    monkeypatch.setenv("IMAP_SSL", "false")

    with pytest.raises(ImapNotConfiguredError, match="SSL"):
        imap_configs_from_env()


def test_m365_without_app_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_m365_env(monkeypatch)
    monkeypatch.setenv("IMAP_AUTH", "m365")
    monkeypatch.setenv("IMAP_USER", "info@fitdemo.example")

    with pytest.raises(ImapNotConfiguredError, match="M365_TENANT_ID"):
        imap_configs_from_env()


def test_m365_without_mailbox_address(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)
    monkeypatch.setenv("IMAP_MAILBOXES", "info")
    monkeypatch.setenv("IMAP_AUTH", "m365")

    with pytest.raises(ImapNotConfiguredError, match="IMAP_INFO_USER"):
        imap_configs_from_env()


def test_unknown_sign_in_method(monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_m365_env(monkeypatch)
    monkeypatch.setenv("IMAP_AUTH", "gmail")
    monkeypatch.setenv("IMAP_USER", "info@fitdemo.example")

    with pytest.raises(ImapNotConfiguredError, match="password oder m365"):
        imap_configs_from_env()


@pytest.mark.parametrize(
    ("name", "user"),
    [("physio", "physio@fitdemo.example"), ("info", "physio@fitdemo.example")],
)
def test_excluded_mailboxes_stay_excluded_with_m365(
    monkeypatch: pytest.MonkeyPatch, name: str, user: str
) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)
    monkeypatch.setenv("IMAP_MAILBOXES", name)
    monkeypatch.setenv("IMAP_AUTH", "m365")
    monkeypatch.setenv(f"IMAP_{name.upper()}_USER", user)

    with pytest.raises(ImapExcludedMailboxError):
        imap_configs_from_env()


# --- fetch ---


def test_fetch_signs_in_with_the_token(session: Session, raw_dir: Path) -> None:
    server = FakeM365Imap({"1": _mail("Probetraining")})

    summary = fetch_new_mail(
        session,
        M365_INFO,
        raw_dir,
        connector=lambda _c: server,
        today=TODAY,
        token_source=lambda: TOKEN,
    )

    assert summary.imported == 1
    assert server.auth_responses == [xoauth2_response("info@fitdemo.example", TOKEN)]
    assert server.logged_in_with is None
    # Everything from M14 still holds: read-only, no change to the mailbox.
    assert server.readonly is True
    assert server.commands == ["SEARCH", "FETCH"]
    assert server.logged_out
    assert session.exec(select(InboxItem)).one().mailbox == "info"


def test_token_is_not_stored(session: Session, raw_dir: Path, engine: Engine) -> None:
    server = FakeM365Imap({"1": _mail("A")})
    fetch_new_mail(
        session,
        M365_INFO,
        raw_dir,
        connector=lambda _c: server,
        today=TODAY,
        token_source=lambda: TOKEN,
    )

    with engine.connect() as connection:
        dump = "\n".join(connection.connection.driver_connection.iterdump())
    assert TOKEN not in dump
    assert all(TOKEN.encode() not in p.read_bytes() for p in raw_dir.rglob("*") if p.is_file())


def test_token_failure_stops_before_sign_in(session: Session, raw_dir: Path) -> None:
    server = FakeM365Imap({"1": _mail("A")})

    def failing() -> str:
        raise M365TokenError("Microsoft 365 lehnt die Anmeldung ab (invalid_client)")

    with pytest.raises(ImapFetchError, match="invalid_client"):
        fetch_new_mail(
            session, M365_INFO, raw_dir, connector=lambda _c: server, token_source=failing
        )

    assert server.auth_responses == []
    assert server.logged_out
    assert session.exec(select(InboxItem)).all() == []


def test_rejected_token_at_the_imap_server(session: Session, raw_dir: Path) -> None:
    server = FakeM365Imap({"1": _mail("A")}, accepted_token="anderes")

    with pytest.raises(ImapFetchError, match="Anmeldung am Postfach fehlgeschlagen") as info:
        fetch_new_mail(
            session, M365_INFO, raw_dir, connector=lambda _c: server, token_source=lambda: TOKEN
        )

    assert TOKEN not in str(info.value)
    assert server.logged_out


def test_token_is_never_sent_to_another_host(session: Session, raw_dir: Path) -> None:
    foreign = ImapConfig(
        host="imap.example.com", user="info@fitdemo.example", password="", auth=AUTH_M365
    )
    server = FakeM365Imap({})
    requested: list[str] = []

    def source() -> str:
        requested.append("token")
        return TOKEN

    with pytest.raises(ImapFetchError, match="nur an"):
        fetch_new_mail(session, foreign, raw_dir, connector=lambda _c: server, token_source=source)

    assert requested == []
    assert server.auth_responses == []


def test_m365_and_password_mailboxes_together(session: Session, raw_dir: Path) -> None:
    servers = {"info": FakeM365Imap({"1": _mail("A")}), "fitness": FakeImap({"1": _mail("B")})}

    report = fetch_all_mailboxes(
        session,
        [M365_INFO, FITNESS],
        raw_dir,
        connector=lambda c: servers[c.name],
        today=TODAY,
        token_source=lambda: TOKEN,
    )

    assert report.imported == 2
    assert servers["fitness"].logged_in_with == ("fitness@fitdemo.example", "x")


def test_cli_fetch_mail_with_m365(
    engine: Engine,
    raw_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture,
) -> None:
    _clear_m365_env(monkeypatch)
    _set_credentials(monkeypatch)
    endpoint = TokenEndpoint()
    server = FakeM365Imap({"1": _mail("A"), "2": _mail("B")})
    monkeypatch.setattr(m365, "_http_post", endpoint)
    monkeypatch.setattr(cli, "engine", engine)
    monkeypatch.setattr("app.inbox.ingest.imap.connect", lambda _config: server)
    monkeypatch.setenv("STORAGE_DIR", str(raw_dir))
    monkeypatch.setenv("IMAP_AUTH", "m365")
    monkeypatch.setenv("IMAP_USER", "info@fitdemo.example")

    assert cli.main(["fetch-mail"]) == 0
    assert cli.main(["fetch-mail"]) == 0

    out = capsys.readouterr().out
    assert "- Info: 2 neue E-Mails" in out
    assert len(endpoint.calls) == 1  # second run reuses the token from memory
    assert TOKEN not in out


# --- HTTP transport (local stub server, no internet) ---


@pytest.fixture
def local_endpoint() -> Iterator[tuple[str, list[bytes]]]:
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    received: list[bytes] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - name required by BaseHTTPRequestHandler
            received.append(self.rfile.read(int(self.headers["Content-Length"])))
            ok = b"client_secret=fiktives-geheimnis" in received[-1]
            body = (
                {"access_token": TOKEN, "expires_in": 3599} if ok else {"error": "invalid_client"}
            )
            payload = json.dumps(body).encode()
            self.send_response(200 if ok else 401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/token", received
    server.shutdown()


def test_http_post_sends_a_form_and_reads_json(local_endpoint: tuple[str, list[bytes]]) -> None:
    url, received = local_endpoint

    status, body = m365._http_post(url, {"client_secret": SECRET, "scope": IMAP_SCOPE}, 5)

    assert (status, body["access_token"]) == (200, TOKEN)
    assert b"scope=https%3A%2F%2Foutlook.office365.com%2F.default" in received[0]


def test_http_post_returns_error_bodies(local_endpoint: tuple[str, list[bytes]]) -> None:
    url, _ = local_endpoint

    assert m365._http_post(url, {"client_secret": "falsch"}, 5) == (
        401,
        {"error": "invalid_client"},
    )


# --- setup guide (acceptance: docs/DEPLOYMENT.md) ---


@pytest.mark.parametrize(
    "step",
    [
        "## Postfächer bei Microsoft 365 (OAuth)",
        "IMAP.AccessAsApp",
        "Administratorzustimmung erteilen",
        "New-ServicePrincipal",
        "Add-MailboxPermission",
        "Get-MailboxPermission -User SP_OBJECT_ID",
        "nie** das Physio-Postfach",
        "IMAP_AUTH=m365",
        "M365_TENANT_ID",
        "M365_CLIENT_ID",
        "M365_CLIENT_SECRET",
        "fetch-mail",
    ],
)
def test_setup_guide_covers_m365(step: str) -> None:
    guide = (Path(__file__).parent.parent / "docs" / "DEPLOYMENT.md").read_text(encoding="utf-8")
    assert step in guide


def test_env_example_documents_m365_without_values() -> None:
    example = (Path(__file__).parent.parent / ".env.example").read_text(encoding="utf-8")
    for key in ("M365_TENANT_ID", "M365_CLIENT_ID", "M365_CLIENT_SECRET"):
        assert f"# {key}=\n" in example
