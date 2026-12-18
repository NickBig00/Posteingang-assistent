"""Fetching new e-mails from one or more mailboxes via IMAP (credentials only from env).

The fetch never changes the original mailbox (ROADMAP M14, ENTSCHEIDUNGEN 2): the folder is
opened read-only (EXAMINE), messages are read with BODY.PEEK and no STORE, COPY, MOVE or
EXPUNGE is ever sent. New messages are found by their UID, remembered per mailbox together
with UIDVALIDITY in `ImapProcessedUid`.

Several mailboxes (ROADMAP M15, ENTSCHEIDUNGEN 8.5): each has a name (e.g. "info") that is
stored on every item it delivers. Only the role mailboxes in `ALLOWED_MAILBOX_NAMES` may be
configured; physio, personal and private mailboxes are refused. Only messages that arrived
on or after a cut-off date are fetched; the date is fixed on the first fetch of a mailbox.

Microsoft 365 (ROADMAP M16, ENTSCHEIDUNGEN 8.6): with `IMAP_<NAME>_AUTH=m365` the mailbox
signs in with an OAuth access token (SASL XOAUTH2) instead of a password; see `m365.py`.
"""

import contextlib
import hashlib
import imaplib
import logging
import os
import re
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Protocol

from sqlmodel import Session, select

from app.core.models import utcnow
from app.inbox.ingest.m365 import (
    M365_IMAP_HOST,
    M365NotConfiguredError,
    M365TokenError,
    m365_credentials_from_env,
    shared_token_provider,
    xoauth2_response,
)
from app.inbox.ingest.service import MAX_UPLOAD_BYTES, ingest_file
from app.inbox.models import ImapMailboxState, ImapProcessedUid, ItemSource

logger = logging.getLogger(__name__)

# Socket timeout so an unresponsive server cannot block a web request indefinitely.
IMAP_TIMEOUT_SECONDS = 30

# Role mailboxes the assistant may read (ROADMAP M15: start with Info, Fitness, Rechnung).
# Adding one is a deliberate decision with its own change, not a configuration detail.
ALLOWED_MAILBOX_NAMES = ("info", "fitness", "rechnung")

# Physio, personal and private mailboxes never reach the assistant (ROADMAP M15). Checked
# in the mailbox name, the local part of the login and the folder, case-insensitively.
EXCLUDED_MAILBOX_TERMS = ("physio", "privat", "persönlich", "persoenlich", "personal")

# Name used when only the single-mailbox variables of M11 (IMAP_HOST, ...) are set.
DEFAULT_MAILBOX_NAME = "info"

# First fetch without IMAP_SINCE: only messages of the last N days (ENTSCHEIDUNGEN 8.5).
DEFAULT_SINCE_DAYS = 30

# Sign-in methods per mailbox (IMAP_<NAME>_AUTH or IMAP_AUTH).
AUTH_PASSWORD = "password"  # noqa: S105 - name of the method, not a secret
AUTH_M365 = "m365"
AUTH_METHODS = (AUTH_PASSWORD, AUTH_M365)

_NAME_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,29}")
# IMAP dates use English month abbreviations regardless of the locale (RFC 3501).
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


class ImapNotConfiguredError(RuntimeError):
    """The IMAP settings are incomplete or invalid."""


class ImapExcludedMailboxError(ImapNotConfiguredError):
    """A physio, personal, private or otherwise unapproved mailbox is configured."""


class ImapFetchError(RuntimeError):
    """The mailbox could not be read."""


@dataclass(frozen=True)
class ImapConfig:
    host: str
    user: str
    password: str
    port: int = 993
    folder: str = "INBOX"
    use_ssl: bool = True
    name: str = DEFAULT_MAILBOX_NAME
    # Explicit cut-off date (IMAP_SINCE); None: fixed on the first fetch (DEFAULT_SINCE_DAYS).
    since: date | None = None
    since_days: int = DEFAULT_SINCE_DAYS
    auth: str = AUTH_PASSWORD

    def __repr__(self) -> str:  # never expose the password or the login
        return (
            f"ImapConfig(name={self.name!r}, host={self.host!r}, user=***, port={self.port}, "
            f"folder={self.folder!r}, auth={self.auth!r})"
        )

    @property
    def label(self) -> str:
        return mailbox_label(self.name)


def mailbox_label(name: str) -> str:
    """Display name of a mailbox, e.g. "info" -> "Info"."""
    return name.replace("_", " ").capitalize()


def exclusion_problem(config: ImapConfig) -> str | None:
    """Why this mailbox must not be read, or None if it may (deterministic check).

    Only the local part of the login is checked: the customer's domain may well contain
    one of the terms (e.g. a fitness and physio studio).
    """
    local_part = config.user.split("@", 1)[0]
    for where, value in (("Name", config.name), ("Login", local_part), ("Ordner", config.folder)):
        lowered = value.casefold()
        if any(term in lowered for term in EXCLUDED_MAILBOX_TERMS):
            # The value itself is not repeated: it may be part of a login.
            return (
                f"Postfach {config.name!r} ist ausgeschlossen ({where} deutet auf ein Physio-, "
                "persönliches oder privates Postfach)"
            )
    if config.name not in ALLOWED_MAILBOX_NAMES:
        allowed = ", ".join(ALLOWED_MAILBOX_NAMES)
        return f"Postfach {config.name!r} ist nicht freigegeben (erlaubt: {allowed})"
    return None


def _setting(name: str, key: str, default: str = "") -> str:
    """`IMAP_<NAME>_<KEY>` if set, otherwise the shared `IMAP_<KEY>`."""
    specific = os.environ.get(f"IMAP_{name.upper()}_{key}", "").strip()
    return specific or os.environ.get(f"IMAP_{key}", "").strip() or default


def _parse_since(raw: str) -> date | None:
    if not raw:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError as error:
        raise ImapNotConfiguredError("IMAP_SINCE muss ein Datum wie 2026-12-01 sein") from error


def _parse_since_days(raw: str) -> int:
    try:
        days = int(raw)
    except ValueError as error:
        raise ImapNotConfiguredError("IMAP_SINCE_DAYS muss eine ganze Zahl sein") from error
    if days < 0:
        raise ImapNotConfiguredError("IMAP_SINCE_DAYS darf nicht negativ sein")
    return days


def _parse_auth(raw: str) -> str:
    auth = raw.lower()
    if auth not in AUTH_METHODS:
        raise ImapNotConfiguredError("IMAP_AUTH muss password oder m365 sein")
    return auth


def _mailbox_config(name: str, *, specific_credentials: bool) -> ImapConfig:
    auth = _parse_auth(_setting(name, "AUTH", AUTH_PASSWORD))
    if auth == AUTH_M365:
        return _m365_mailbox_config(name, specific_credentials=specific_credentials)
    if specific_credentials:
        user = os.environ.get(f"IMAP_{name.upper()}_USER", "").strip()
        password = os.environ.get(f"IMAP_{name.upper()}_PASSWORD", "")
        missing = f"IMAP_{name.upper()}_USER und IMAP_{name.upper()}_PASSWORD"
    else:
        user = os.environ.get("IMAP_USER", "").strip()
        password = os.environ.get("IMAP_PASSWORD", "")
        missing = "IMAP_USER und IMAP_PASSWORD"
    host = _setting(name, "HOST")
    if not host:
        raise ImapNotConfiguredError(f"IMAP_HOST fehlt für Postfach {name!r}")
    if not user or not password:
        raise ImapNotConfiguredError(f"{missing} müssen gesetzt sein")
    try:
        port = int(_setting(name, "PORT", "993"))
    except ValueError as error:
        raise ImapNotConfiguredError(f"IMAP_PORT für Postfach {name!r} ist keine Zahl") from error
    config = ImapConfig(
        host=host,
        user=user,
        password=password,
        port=port,
        folder=_setting(name, "FOLDER", "INBOX"),
        use_ssl=_setting(name, "SSL", "true").lower() not in {"0", "false", "no"},
        name=name,
        since=_parse_since(_setting(name, "SINCE")),
        since_days=_parse_since_days(_setting(name, "SINCE_DAYS", str(DEFAULT_SINCE_DAYS))),
    )
    problem = exclusion_problem(config)
    if problem:
        raise ImapExcludedMailboxError(problem)
    return config


def _m365_mailbox_config(name: str, *, specific_credentials: bool) -> ImapConfig:
    """Mailbox at Microsoft 365: login is the mailbox address, no password (M16)."""
    variable = f"IMAP_{name.upper()}_USER" if specific_credentials else "IMAP_USER"
    user = os.environ.get(variable, "").strip()
    if not user:
        raise ImapNotConfiguredError(f"{variable} (Adresse des Postfachs) muss gesetzt sein")
    host = _setting(name, "HOST", M365_IMAP_HOST).lower()
    if host != M365_IMAP_HOST:
        # The token must never reach another server.
        raise ImapNotConfiguredError(
            f"Postfach {name!r}: mit IMAP_AUTH=m365 ist nur der Host {M365_IMAP_HOST} erlaubt"
        )
    if _setting(name, "SSL", "true").lower() in {"0", "false", "no"}:
        raise ImapNotConfiguredError(f"Postfach {name!r}: mit IMAP_AUTH=m365 nur mit SSL")
    try:
        port = int(_setting(name, "PORT", "993"))
    except ValueError as error:
        raise ImapNotConfiguredError(f"IMAP_PORT für Postfach {name!r} ist keine Zahl") from error
    try:
        m365_credentials_from_env()  # fail early on the setup page, not only on fetch
    except M365NotConfiguredError as error:
        raise ImapNotConfiguredError(str(error)) from error
    config = ImapConfig(
        host=host,
        user=user,
        password="",
        port=port,
        folder=_setting(name, "FOLDER", "INBOX"),
        use_ssl=True,
        name=name,
        since=_parse_since(_setting(name, "SINCE")),
        since_days=_parse_since_days(_setting(name, "SINCE_DAYS", str(DEFAULT_SINCE_DAYS))),
        auth=AUTH_M365,
    )
    problem = exclusion_problem(config)
    if problem:
        raise ImapExcludedMailboxError(problem)
    return config


def imap_configs_from_env() -> list[ImapConfig]:
    """All configured mailboxes; an empty list if IMAP is not configured at all.

    `IMAP_MAILBOXES=info,fitness,rechnung` with `IMAP_<NAME>_USER` and
    `IMAP_<NAME>_PASSWORD` per mailbox; host, port, folder, SSL and cut-off date may be set
    per mailbox (`IMAP_<NAME>_HOST`) or shared (`IMAP_HOST`). Without `IMAP_MAILBOXES` the
    single-mailbox variables of M11 configure the mailbox "info". Any invalid or excluded
    mailbox stops the whole configuration, so nothing is fetched by mistake.

    `IMAP_AUTH=m365` (shared or per mailbox) signs in at Microsoft 365 via OAuth (M16);
    `IMAP_HOST` may then be left out.
    """
    raw_names = os.environ.get("IMAP_MAILBOXES", "").strip()
    if not raw_names:
        single = os.environ.get("IMAP_HOST", "").strip() or os.environ.get("IMAP_AUTH", "").strip()
        if not single:
            return []
        return [_mailbox_config(DEFAULT_MAILBOX_NAME, specific_credentials=False)]
    names = [n.strip().lower() for n in raw_names.split(",") if n.strip()]
    for name in names:
        if not _NAME_PATTERN.fullmatch(name):
            raise ImapNotConfiguredError(
                "IMAP_MAILBOXES: Namen nur aus Kleinbuchstaben, Ziffern und _ (z. B. info)"
            )
    if len(set(names)) != len(names):
        raise ImapNotConfiguredError("IMAP_MAILBOXES enthält einen Namen doppelt")
    return [_mailbox_config(name, specific_credentials=True) for name in names]


class ImapClient(Protocol):
    def login(self, user: str, password: str) -> object: ...
    def authenticate(self, mechanism: str, authobject: Callable[[bytes], bytes]) -> object: ...
    def select(self, mailbox: str = ..., readonly: bool = ...) -> tuple[str, list]: ...
    def uid(self, command: str, *args: str | None) -> tuple[str, list]: ...
    def response(self, code: str) -> tuple[str, list]: ...
    def logout(self) -> object: ...


def connect(config: ImapConfig) -> ImapClient:
    if config.use_ssl:
        return imaplib.IMAP4_SSL(
            config.host,
            config.port,
            ssl_context=ssl.create_default_context(),
            timeout=IMAP_TIMEOUT_SECONDS,
        )
    return imaplib.IMAP4(config.host, config.port, timeout=IMAP_TIMEOUT_SECONDS)


@dataclass
class FetchSummary:
    imported: int = 0
    duplicates: int = 0
    skipped: int = 0


def _message_bytes(fetch_data: list) -> bytes | None:
    for part in fetch_data:
        if isinstance(part, tuple) and len(part) == 2 and isinstance(part[1], bytes):
            return part[1]
    return None


def mailbox_key(config: ImapConfig) -> str:
    """Stable, pseudonymous key of account and folder for the UID marker.

    A hash, so the database holds no login name; it changes if host, port, user or folder do.
    """
    identity = f"{config.host.lower()}:{config.port}|{config.user.lower()}|{config.folder}"
    return hashlib.sha256(identity.encode()).hexdigest()


def _uidvalidity(client: ImapClient) -> int:
    """UIDVALIDITY of the selected folder (RFC 3501 requires the server to send it)."""
    _, data = client.response("UIDVALIDITY")
    try:
        return int(data[0])
    except (IndexError, TypeError, ValueError) as error:
        # Without UIDVALIDITY a UID cannot be trusted; refuse rather than guess.
        raise ImapFetchError("Postfach meldet keine UIDVALIDITY") from error


def _processed_uids(session: Session, mailbox: str, uidvalidity: int) -> set[int]:
    query = select(ImapProcessedUid.uid).where(
        ImapProcessedUid.mailbox == mailbox, ImapProcessedUid.uidvalidity == uidvalidity
    )
    return set(session.exec(query).all())


def _remember(session: Session, mailbox: str, uidvalidity: int, uid: int) -> None:
    session.add(ImapProcessedUid(mailbox=mailbox, uidvalidity=uidvalidity, uid=uid))
    session.commit()


def imap_date(day: date) -> str:
    """`01-Dec-2026`: the date format of IMAP SEARCH, independent of the locale."""
    return f"{day.day:02d}-{_MONTHS[day.month - 1]}-{day.year}"


def fetch_since(
    session: Session, config: ImapConfig, mailbox: str, today: date | None = None
) -> date:
    """Cut-off date of this mailbox; fixed and stored on its first fetch.

    An explicit IMAP_SINCE always wins (and replaces the stored date); otherwise the first
    fetch stores today minus `since_days`, and every later fetch keeps that date, so no
    message is missed if the fetch did not run for a while.
    """
    state = session.get(ImapMailboxState, mailbox)
    if config.since is not None:
        since = config.since
    elif state is not None:
        return state.since
    else:
        since = (today or utcnow().date()) - timedelta(days=config.since_days)
    if state is None:
        state = ImapMailboxState(mailbox=mailbox, name=config.name, since=since)
    elif state.since == since:
        return since
    state.since = since
    session.add(state)
    session.commit()
    return since


# Returns an OAuth access token for Microsoft 365 mailboxes; replaceable in tests.
TokenSource = Callable[[], str]


def _m365_token() -> str:
    try:
        return shared_token_provider(m365_credentials_from_env()).token()
    except M365NotConfiguredError as error:
        raise ImapFetchError(str(error)) from error


def _sign_in(client: ImapClient, config: ImapConfig, token_source: TokenSource | None) -> None:
    if config.auth != AUTH_M365:
        client.login(config.user, config.password)
        return
    if config.host != M365_IMAP_HOST or not config.use_ssl:  # second check before sending
        raise ImapFetchError(f"Token wird nur an {M365_IMAP_HOST} mit SSL gesendet")
    try:
        token = (token_source or _m365_token)()
    except M365TokenError as error:
        raise ImapFetchError(str(error)) from error
    response = xoauth2_response(config.user, token)
    client.authenticate("XOAUTH2", lambda _challenge: response)


def fetch_new_mail(
    session: Session,
    config: ImapConfig,
    raw_dir: Path,
    connector: Callable[[ImapConfig], ImapClient] | None = None,
    today: date | None = None,
    token_source: TokenSource | None = None,
) -> FetchSummary:
    """Import every message since the cut-off date whose UID has not been handled yet.

    Read and unread messages alike; each item gets the mailbox name (M15).

    The mailbox stays unchanged: read-only EXAMINE, BODY.PEEK, no flags, no moving or
    deleting. A UID is remembered once its message is imported, already present (content
    hash) or too large; a failed fetch is retried on the next run.
    """
    summary = FetchSummary()
    try:
        client = (connector or connect)(config)
    except (OSError, imaplib.IMAP4.error) as error:
        raise ImapFetchError(
            f"Anmeldung am Postfach fehlgeschlagen ({type(error).__name__})"
        ) from error
    try:
        _sign_in(client, config, token_source)
    except (OSError, imaplib.IMAP4.error, ImapFetchError) as error:
        with contextlib.suppress(OSError, imaplib.IMAP4.error):
            client.logout()
        if isinstance(error, ImapFetchError):
            raise
        raise ImapFetchError(
            f"Anmeldung am Postfach fehlgeschlagen ({type(error).__name__})"
        ) from error
    try:
        status, _ = client.select(config.folder, readonly=True)
        if status != "OK":
            raise ImapFetchError(f"Ordner {config.folder!r} nicht verfügbar")
        mailbox = mailbox_key(config)
        uidvalidity = _uidvalidity(client)
        since = fetch_since(session, config, mailbox, today)
        status, data = client.uid("SEARCH", None, "SINCE", imap_date(since))
        if status != "OK":
            raise ImapFetchError("Suche nach neuen Nachrichten fehlgeschlagen")
        known = _processed_uids(session, mailbox, uidvalidity)
        uids = sorted({int(raw) for raw in data[0].split()} if data and data[0] else set())
        for uid in (u for u in uids if u not in known):
            status, fetched = client.uid("FETCH", str(uid), "(BODY.PEEK[])")
            content = _message_bytes(fetched) if status == "OK" else None
            if content is None:
                summary.skipped += 1  # transient: try again next run
                continue
            if len(content) > MAX_UPLOAD_BYTES:
                summary.skipped += 1  # permanent: do not download it again on every run
                _remember(session, mailbox, uidvalidity, uid)
                continue
            result = ingest_file(
                session,
                f"imap-{config.name}-{uid}.eml",
                content,
                ItemSource.IMAP,
                raw_dir,
                mailbox=config.name,
            )
            _remember(session, mailbox, uidvalidity, uid)
            if result.created:
                summary.imported += 1
            else:
                summary.duplicates += 1
    except (OSError, imaplib.IMAP4.error) as error:  # OSError: connection lost, timeout
        raise ImapFetchError(
            f"Postfach konnte nicht gelesen werden ({type(error).__name__})"
        ) from error
    finally:
        with contextlib.suppress(OSError, imaplib.IMAP4.error):
            client.logout()
    logger.info(
        "imap fetch (%s): %d imported, %d duplicates, %d skipped",
        config.name,
        summary.imported,
        summary.duplicates,
        summary.skipped,
    )
    return summary


@dataclass
class MailboxFetchResult:
    name: str
    summary: FetchSummary | None = None
    error: str | None = None

    @property
    def label(self) -> str:
        return mailbox_label(self.name)


@dataclass
class FetchReport:
    results: list[MailboxFetchResult] = field(default_factory=list)

    @property
    def imported(self) -> int:
        return sum(r.summary.imported for r in self.results if r.summary)

    @property
    def failed(self) -> list[MailboxFetchResult]:
        return [r for r in self.results if r.error]


def fetch_all_mailboxes(
    session: Session,
    configs: list[ImapConfig],
    raw_dir: Path,
    connector: Callable[[ImapConfig], ImapClient] | None = None,
    today: date | None = None,
    token_source: TokenSource | None = None,
) -> FetchReport:
    """Fetch every configured mailbox; one unreachable mailbox does not stop the others."""
    report = FetchReport()
    for config in configs:
        try:
            summary = fetch_new_mail(session, config, raw_dir, connector, today, token_source)
        except ImapFetchError as error:
            report.results.append(MailboxFetchResult(config.name, error=str(error)))
        else:
            report.results.append(MailboxFetchResult(config.name, summary=summary))
    return report


def report_lines(report: FetchReport) -> list[str]:
    """One German line per mailbox for the web page and the CLI."""
    lines = []
    for result in report.results:
        if result.summary is None:
            lines.append(f"{result.label}: {result.error}")
            continue
        line = f"{result.label}: {result.summary.imported} neue E-Mails"
        if result.summary.duplicates or result.summary.skipped:
            line += (
                f" ({result.summary.duplicates} bereits vorhanden, "
                f"{result.summary.skipped} übersprungen)"
            )
        lines.append(line)
    return lines
