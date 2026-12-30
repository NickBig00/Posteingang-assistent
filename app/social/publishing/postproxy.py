"""Postproxy (https://postproxy.dev), company and servers in the EU.

Uses the REST API directly: create, read and delete posts, list accounts. Every write carries
an idempotency key, so a repeated request after a lost answer does not post twice. Neither
post content nor the API key is ever logged.
"""

import os
from datetime import UTC

import httpx
from pydantic import AwareDatetime, BaseModel, ValidationError

from app.core.provider_errors import (
    MAX_DETAIL,
    ProviderConfigError,
    mask_secrets,
    require_valid_api_key,
)
from app.social.models import Channel
from app.social.publishing.base import (
    PublishingError,
    PublishingGoneError,
    PublishingProvider,
    PublishingUnclearError,
    PublishRequest,
    RemotePost,
    RemoteStatus,
)

BASE_URL = "https://api.postproxy.dev/api"
KEY_VARIABLE = "POSTPROXY_API_KEY"
INSTAGRAM_VARIABLE = "POSTPROXY_INSTAGRAM_PROFILE_ID"
FACEBOOK_VARIABLE = "POSTPROXY_FACEBOOK_PROFILE_ID"
FACEBOOK_PAGE_VARIABLE = "POSTPROXY_FACEBOOK_PAGE_ID"

# LinkedIn is not connected: posts there stay manual (ENTSCHEIDUNGEN 8.15).
_PLATFORMS = {
    Channel.INSTAGRAM_POST: "instagram",
    Channel.INSTAGRAM_STORY: "instagram",
    Channel.FACEBOOK: "facebook",
}
_PROFILE_VARIABLES = {"instagram": INSTAGRAM_VARIABLE, "facebook": FACEBOOK_VARIABLE}
# Facebook accepts at most 4 MB per image, Instagram 8 MB.
MAX_IMAGE_BYTES = 4 * 1024 * 1024
# Uploads of up to ten images may take a while; connecting must not.
_TIMEOUT = httpx.Timeout(60.0, connect=10.0)
SEND_ATTEMPTS = 2


def _env(name: str) -> str:
    return (os.environ.get(name) or "").strip()


def postproxy_problems() -> list[str]:
    """Missing settings (names of variables only, never values)."""
    problems = []
    try:
        if not _env(KEY_VARIABLE):
            problems.append(f"{KEY_VARIABLE} fehlt (API-Schlüssel von Postproxy)")
        require_valid_api_key(KEY_VARIABLE)
    except ProviderConfigError as error:
        problems.append(str(error))
    if not _env(INSTAGRAM_VARIABLE) and not _env(FACEBOOK_VARIABLE):
        problems.append(f"{INSTAGRAM_VARIABLE} oder {FACEBOOK_VARIABLE} fehlt (verbundenes Konto)")
    if _env(FACEBOOK_VARIABLE) and not _env(FACEBOOK_PAGE_VARIABLE):
        problems.append(f"{FACEBOOK_PAGE_VARIABLE} fehlt (Facebook-Seite, auf der gepostet wird)")
    return problems


class _ErrorDetails(BaseModel):
    platform_error_message: str | None = None
    postproxy_note: str | None = None


class _Platform(BaseModel):
    status: str
    permalink: str | None = None
    error: str | None = None
    error_details: _ErrorDetails | None = None
    attempted_at: AwareDatetime | None = None


class _Media(BaseModel):
    status: str = ""
    error_message: str | None = None


class _Post(BaseModel):
    """The part of the answer this application needs."""

    id: str
    status: str
    scheduled_at: str | None = None
    media: list[_Media] = []
    platforms: list[_Platform] = []


class Account(BaseModel):
    id: str
    name: str = ""
    platform: str = ""
    status: str = ""


class Page(BaseModel):
    id: str
    name: str = ""


class _Accounts(BaseModel):
    data: list[Account] = []


class _Pages(BaseModel):
    data: list[Page] = []


def _short(text: str) -> str:
    clean = " ".join(mask_secrets(text).split())
    return clean if len(clean) <= MAX_DETAIL else clean[: MAX_DETAIL - 1] + "…"


def _remote_post(post: _Post) -> RemotePost:
    """Overall and per-platform status as one state (each request has exactly one platform)."""
    if post.status == "media_processing_failed":
        reason = next((m.error_message for m in post.media if m.error_message), None)
        return RemotePost(
            post.id, RemoteStatus.FAILED, error=_short(reason or "Bild nicht verarbeitet")
        )
    if post.status in ("pending", "scheduled"):
        status = RemoteStatus.SCHEDULED if post.scheduled_at else RemoteStatus.PROCESSING
        return RemotePost(post.id, status)
    # "processed" only means that posting was started; the platform status decides.
    platform = post.platforms[0] if post.platforms else None
    if platform is None:
        return RemotePost(post.id, RemoteStatus.PROCESSING)
    if platform.status == "published":
        link = platform.permalink or ""
        return RemotePost(
            post.id,
            RemoteStatus.PUBLISHED,
            permalink=link if link.startswith("https://") else None,
            posted_at=platform.attempted_at,
        )
    if platform.status in ("failed", "deleted"):
        details = platform.error_details
        reason = (
            (details.platform_error_message or details.postproxy_note if details else None)
            or platform.error
            or "ohne Begründung"
        )
        return RemotePost(post.id, RemoteStatus.FAILED, error=_short(reason))
    return RemotePost(post.id, RemoteStatus.PROCESSING)


def _reason(response: httpx.Response) -> str:
    try:
        body = response.json()
    except ValueError:
        return f"HTTP {response.status_code}"
    parts: list[str] = []
    if isinstance(body, dict):
        for key in ("message", "error", "errors"):
            value = body.get(key)
            if isinstance(value, list):
                parts += [str(v) for v in value]
            elif value:
                parts.append(str(value))
    return _short(f"HTTP {response.status_code}: {' '.join(parts)}".rstrip(": "))


class PostproxyProvider(PublishingProvider):
    name = "postproxy"
    label = "Postproxy"

    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        require_valid_api_key(KEY_VARIABLE)
        if not _env(KEY_VARIABLE):
            raise ProviderConfigError(f"{KEY_VARIABLE} fehlt (API-Schlüssel von Postproxy)")
        self._transport = transport

    def supports(self, channel: Channel) -> bool:
        platform = _PLATFORMS.get(channel)
        if platform is None or not _env(_PROFILE_VARIABLES[platform]):
            return False
        return platform != "facebook" or bool(_env(FACEBOOK_PAGE_VARIABLE))

    def _call(self, method: str, path: str, **kwargs: object) -> httpx.Response:
        headers = {"Authorization": f"Bearer {_env(KEY_VARIABLE)}", "Accept": "application/json"}
        headers.update(kwargs.pop("headers", None) or {})  # type: ignore[call-overload]
        with httpx.Client(transport=self._transport, timeout=_TIMEOUT) as client:
            response = client.request(
                method,
                f"{BASE_URL}{path}",
                headers=headers,
                **kwargs,  # type: ignore[arg-type]
            )
        code = response.status_code
        if response.is_success:
            return response
        if code == 404:
            raise PublishingGoneError("Postproxy kennt diesen Beitrag nicht (mehr).")
        if code >= 500 or code == 409:
            raise PublishingUnclearError(f"Postproxy: Störung oder Konflikt ({_reason(response)}).")
        if code == 401:
            raise PublishingError(
                f"Postproxy lehnt den API-Schlüssel ab. Bitte {KEY_VARIABLE} prüfen."
            )
        if code == 429:
            raise PublishingError(
                f"Postproxy: Kontingent oder Limit erreicht ({_reason(response)})."
            )
        raise PublishingError(f"Postproxy hat die Anfrage abgelehnt ({_reason(response)}).")

    def _read(self, path: str) -> httpx.Response:
        try:
            return self._call("GET", path)
        except httpx.HTTPError as error:
            raise PublishingError("Postproxy ist nicht erreichbar.") from error

    def publish(self, request: PublishRequest) -> RemotePost:
        if not self.supports(request.channel):
            raise PublishingError("Für diesen Kanal ist kein Konto verbunden.")
        if any(len(image) > MAX_IMAGE_BYTES for image in request.images):
            raise PublishingError("Ein Bild ist größer als 4 MB und wird nicht angenommen.")
        platform = _PLATFORMS[request.channel]
        story = request.channel is Channel.INSTAGRAM_STORY
        params: dict[str, str] = {"format": "story" if story else "post"}
        if platform == "facebook":
            params["page_id"] = _env(FACEBOOK_PAGE_VARIABLE)
        if request.made_with_ai:
            params["made_with_ai"] = "true"
        form: dict[str, str | list[str]] = {
            "post[body]": request.text,
            "profiles[]": [_env(_PROFILE_VARIABLES[platform])],
            **{f"platforms[{platform}][{key}]": value for key, value in params.items()},
        }
        if request.scheduled_at is not None:
            form["post[scheduled_at]"] = request.scheduled_at.astimezone(UTC).isoformat()
        files = [
            ("media[]", (f"{number:02d}.jpg", image, "image/jpeg"))
            for number, image in enumerate(request.images, start=1)
        ]
        # The idempotency key already prevents double posts. The content check on top would
        # refuse a post that was stopped and planned again for another time.
        headers = {"Idempotency-Key": request.idempotency_key, "X-Skip-Duplicate-Check": "true"}
        return self._send(form, files, headers)

    def _send(
        self,
        form: dict[str, str | list[str]],
        files: list[tuple[str, tuple[str, bytes, str]]],
        headers: dict[str, str],
    ) -> RemotePost:
        """Send, repeating once with the same key when the answer got lost."""
        # An earlier attempt may have arrived: from then on a failure is never "not sent".
        maybe_sent = False
        problem = "Postproxy ist nicht erreichbar."
        for _ in range(SEND_ATTEMPTS):
            try:
                response = self._call(
                    "POST", "/posts", data=form, files=files or None, headers=headers
                )
                return _remote_post(_Post.model_validate(response.json()))
            except (httpx.ConnectError, httpx.ConnectTimeout):
                problem = "Postproxy ist nicht erreichbar."
            except httpx.HTTPError:
                maybe_sent, problem = True, "Postproxy hat nicht geantwortet."
            except PublishingUnclearError as error:
                maybe_sent, problem = True, str(error)
            except (ValidationError, ValueError):
                maybe_sent, problem = True, "Postproxy hat unverständlich geantwortet."
            except PublishingError as error:
                if maybe_sent:
                    raise PublishingUnclearError(str(error)) from error
                raise
        raise (PublishingUnclearError if maybe_sent else PublishingError)(problem)

    def fetch(self, remote_id: str) -> RemotePost:
        try:
            return _remote_post(_Post.model_validate(self._read(f"/posts/{remote_id}").json()))
        except (ValidationError, ValueError) as error:
            raise PublishingError("Postproxy hat unverständlich geantwortet.") from error

    def delete(self, remote_id: str) -> None:
        try:
            self._call("DELETE", f"/posts/{remote_id}")
        except PublishingGoneError:
            return
        except httpx.HTTPError as error:
            raise PublishingError("Postproxy ist nicht erreichbar.") from error

    # --- set-up help (`social-accounts`) ---

    def accounts(self) -> list[Account]:
        try:
            return _Accounts.model_validate(self._read("/profiles").json()).data
        except (ValidationError, ValueError) as error:
            raise PublishingError("Postproxy hat unverständlich geantwortet.") from error

    def pages(self, account_id: str) -> list[Page]:
        try:
            return _Pages.model_validate(
                self._read(f"/profiles/{account_id}/placements").json()
            ).data
        except (ValidationError, ValueError) as error:
            raise PublishingError("Postproxy hat unverständlich geantwortet.") from error
