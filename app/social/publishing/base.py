"""Interface shared by all publishing backends."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.social.models import Channel


class PublishingError(Exception):
    """The service refused the request or could not be reached (German message for the UI).

    Nothing was posted or changed.
    """


class PublishingUnclearError(PublishingError):
    """No usable answer: the service may or may not have accepted the request."""


class PublishingGoneError(PublishingError):
    """The service does not know the post (any more)."""


class RemoteStatus(StrEnum):
    SCHEDULED = "scheduled"
    PROCESSING = "processing"
    PUBLISHED = "published"
    FAILED = "failed"


@dataclass(frozen=True)
class PublishRequest:
    channel: Channel
    # Text with hashtags; empty for stories.
    text: str
    # Finished JPEGs in posting order (several: carousel).
    images: list[bytes] = field(default_factory=list)
    # None: post right away. Otherwise an aware point in time.
    scheduled_at: datetime | None = None
    # At least one image was made or edited with AI: the platform shows its AI label.
    made_with_ai: bool = False
    # Same key, same post: a repeated request never posts twice.
    idempotency_key: str = ""


@dataclass(frozen=True)
class RemotePost:
    remote_id: str
    status: RemoteStatus
    permalink: str | None = None
    error: str | None = None
    # When the service posted it (None: not reported).
    posted_at: datetime | None = None


class PublishingProvider(ABC):
    """A publishing backend. It only transports finished content; approval, audit and state
    live in the calling service."""

    name: str
    label: str

    @abstractmethod
    def supports(self, channel: Channel) -> bool:
        """An account for this channel is connected and configured."""

    @abstractmethod
    def publish(self, request: PublishRequest) -> RemotePost:
        """Post now or schedule."""

    @abstractmethod
    def fetch(self, remote_id: str) -> RemotePost:
        """Current state of a post."""

    @abstractmethod
    def delete(self, remote_id: str) -> None:
        """Delete the post at the service (stops a scheduled one; never touches the platform).

        A post the service no longer knows counts as deleted.
        """
