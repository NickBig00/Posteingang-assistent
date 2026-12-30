"""Offline provider for tests and local use: nothing is ever posted.

Stateless: the remote id carries the planned time, so it survives a restart.
"""

import uuid
from datetime import UTC, datetime

from app.core.models import utcnow
from app.social.models import Channel
from app.social.publishing.base import (
    PublishingGoneError,
    PublishingProvider,
    PublishRequest,
    RemotePost,
    RemoteStatus,
)


class FakePublishingProvider(PublishingProvider):
    name = "fake"
    label = "Test-Anbieter"

    def supports(self, channel: Channel) -> bool:
        return channel is not Channel.LINKEDIN

    def publish(self, request: PublishRequest) -> RemotePost:
        when = request.scheduled_at or utcnow()
        remote_id = f"fake-{uuid.uuid4().hex}-{int(when.timestamp())}"
        scheduled = request.scheduled_at is not None
        return RemotePost(
            remote_id, RemoteStatus.SCHEDULED if scheduled else RemoteStatus.PROCESSING
        )

    def fetch(self, remote_id: str) -> RemotePost:
        try:
            when = datetime.fromtimestamp(int(remote_id.rsplit("-", 1)[1]), UTC)
        except (IndexError, ValueError) as error:
            raise PublishingGoneError("Der Beitrag ist nicht bekannt.") from error
        if when > utcnow():
            return RemotePost(remote_id, RemoteStatus.SCHEDULED)
        return RemotePost(remote_id, RemoteStatus.PUBLISHED)

    def delete(self, remote_id: str) -> None:
        return None
