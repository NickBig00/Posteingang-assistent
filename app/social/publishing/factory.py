"""Choice of the publishing backend (env `PUBLISHING_PROVIDER`); off unless set."""

import os

from app.core.provider_errors import ProviderConfigError
from app.social.publishing.base import PublishingProvider
from app.social.publishing.fake import FakePublishingProvider
from app.social.publishing.postproxy import PostproxyProvider, postproxy_problems

PROVIDER_VARIABLE = "PUBLISHING_PROVIDER"
PROVIDERS = ("fake", "postproxy")
_OFF = {"", "off", "none", "aus"}


def _name() -> str:
    return (os.environ.get(PROVIDER_VARIABLE) or "").strip().lower()


def publishing_problems(*, production: bool = False) -> list[str]:
    """Why direct posting cannot be used although it is switched on (empty: off or ready)."""
    name = _name()
    if name in _OFF:
        return []
    if name == "fake" and production:
        return [f"{PROVIDER_VARIABLE} darf im Produktivbetrieb nicht „fake“ sein"]
    if name not in PROVIDERS:
        return [f"{PROVIDER_VARIABLE} muss leer oder „postproxy“ sein"]
    return postproxy_problems() if name == "postproxy" else []


def get_publishing_provider() -> PublishingProvider | None:
    """The configured provider; None when direct posting is off or not usable."""
    if _name() in _OFF or publishing_problems():
        return None
    try:
        return FakePublishingProvider() if _name() == "fake" else PostproxyProvider()
    except ProviderConfigError:
        return None
