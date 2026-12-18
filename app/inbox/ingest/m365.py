"""Sign-in to Microsoft 365 mailboxes via OAuth 2.0 (ROADMAP M16, ENTSCHEIDUNGEN 8.6).

Exchange Online no longer accepts IMAP with a password. The assistant signs in as an app
(client credentials flow): Entra ID issues a short-lived access token for the app
registration, which is sent to the IMAP server with SASL XOAUTH2. Which mailboxes the app may
open is granted per mailbox in Exchange Online (see docs/DEPLOYMENT.md).

Credentials (tenant ID, client ID, client secret) come only from the environment. The access
token lives only in the memory of the running process: it is never written to the database,
to a file or to the log. There is no refresh token in this flow.
"""

import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

logger = logging.getLogger(__name__)

# The only IMAP host an M365 token is ever sent to (the token's audience). Any other host
# is refused, so a misconfiguration cannot hand the token to a foreign server.
M365_IMAP_HOST = "outlook.office365.com"
# Fixed sign-in endpoint (Entra ID, global cloud) and scope of the Exchange Online resource.
TOKEN_URL_TEMPLATE = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"  # noqa: S105
IMAP_SCOPE = "https://outlook.office365.com/.default"

TOKEN_TIMEOUT_SECONDS = 30
# Renew the token this long before it expires, so it cannot run out during a fetch.
TOKEN_RENEW_BEFORE_SECONDS = 300

_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
# OAuth error codes are short ASCII words (RFC 6749 5.2); anything else is not repeated.
_ERROR_CODE = re.compile(r"[a-z_]{1,40}")


class M365NotConfiguredError(RuntimeError):
    """The Microsoft 365 settings are incomplete or invalid."""


class M365TokenError(RuntimeError):
    """No access token could be obtained from Entra ID."""


@dataclass(frozen=True)
class M365Credentials:
    tenant_id: str
    client_id: str
    client_secret: str

    def __repr__(self) -> str:  # never expose the secret
        return f"M365Credentials(tenant_id={self.tenant_id!r}, client_id=***, client_secret=***)"

    @property
    def token_url(self) -> str:
        return TOKEN_URL_TEMPLATE.format(tenant=self.tenant_id)


def m365_credentials_from_env() -> M365Credentials:
    """`M365_TENANT_ID`, `M365_CLIENT_ID` and `M365_CLIENT_SECRET`, all required.

    Tenant and client must be IDs (GUIDs): a domain name or "common" is refused, so the
    token URL is always built from a checked value.
    """
    tenant = os.environ.get("M365_TENANT_ID", "").strip().lower()
    client = os.environ.get("M365_CLIENT_ID", "").strip().lower()
    secret = os.environ.get("M365_CLIENT_SECRET", "").strip()
    if not tenant or not client or not secret:
        raise M365NotConfiguredError(
            "M365_TENANT_ID, M365_CLIENT_ID und M365_CLIENT_SECRET müssen gesetzt sein"
        )
    if not _GUID.fullmatch(tenant):
        raise M365NotConfiguredError("M365_TENANT_ID muss die Verzeichnis-ID (GUID) sein")
    if not _GUID.fullmatch(client):
        raise M365NotConfiguredError("M365_CLIENT_ID muss die Anwendungs-ID (GUID) sein")
    return M365Credentials(tenant_id=tenant, client_id=client, client_secret=secret)


# (url, form fields, timeout) -> HTTP status and parsed JSON body; replaceable in tests.
TokenPost = Callable[[str, dict[str, str], float], tuple[int, dict[str, object]]]


def _http_post(url: str, form: dict[str, str], timeout: float) -> tuple[int, dict[str, object]]:
    data = urllib.parse.urlencode(form).encode()
    request = urllib.request.Request(  # noqa: S310 - URL is the fixed https endpoint above
        url,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        try:
            body = json.loads(error.read() or b"{}")
        except ValueError:
            body = {}
        return error.code, body if isinstance(body, dict) else {}


def _error_code(body: dict[str, object]) -> str:
    code = body.get("error")
    return code if isinstance(code, str) and _ERROR_CODE.fullmatch(code) else "unbekannt"


class M365TokenProvider:
    """Fetches and caches the app's access token, in memory only."""

    def __init__(
        self,
        credentials: M365Credentials,
        post: TokenPost | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._credentials = credentials
        self._post = post or _http_post
        self._clock = clock
        self._token: str | None = None
        self._expires_at = 0.0
        self._lock = threading.Lock()

    def __repr__(self) -> str:  # never expose the token
        return f"M365TokenProvider({self._credentials!r})"

    def token(self) -> str:
        with self._lock:
            now = self._clock()
            if self._token is None or now >= self._expires_at - TOKEN_RENEW_BEFORE_SECONDS:
                self._token, lifetime = self._request()
                self._expires_at = now + lifetime
            return self._token

    def _request(self) -> tuple[str, float]:
        form = {
            "grant_type": "client_credentials",
            "client_id": self._credentials.client_id,
            "client_secret": self._credentials.client_secret,
            "scope": IMAP_SCOPE,
        }
        try:
            status, body = self._post(self._credentials.token_url, form, TOKEN_TIMEOUT_SECONDS)
        except (OSError, ValueError) as error:
            raise M365TokenError(
                f"Microsoft 365 nicht erreichbar ({type(error).__name__})"
            ) from error
        token = body.get("access_token")
        if status != 200 or not isinstance(token, str) or not token:
            # Only the OAuth error code: the description may contain IDs of the tenant.
            raise M365TokenError(f"Microsoft 365 lehnt die Anmeldung ab ({_error_code(body)})")
        try:
            lifetime = float(str(body.get("expires_in", 0)))
        except ValueError:
            lifetime = 0.0
        logger.info("m365 access token obtained")
        return token, max(lifetime, 0.0)


_providers: dict[M365Credentials, M365TokenProvider] = {}
_providers_lock = threading.Lock()


def shared_token_provider(credentials: M365Credentials) -> M365TokenProvider:
    """One provider per set of credentials for the whole process (token reused)."""
    with _providers_lock:
        provider = _providers.get(credentials)
        if provider is None:
            provider = _providers[credentials] = M365TokenProvider(credentials)
        return provider


def xoauth2_response(user: str, token: str) -> bytes:
    """Initial client response of SASL XOAUTH2 for IMAP (imaplib encodes it in base64)."""
    return f"user={user}\x01auth=Bearer {token}\x01\x01".encode()
