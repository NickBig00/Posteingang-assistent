"""Platform limits of the post text per channel. Platform facts, not brand configuration.

Stories have no post text (`IMAGE_ONLY_CHANNELS`), so there are no limits for them.
"""

from dataclasses import dataclass

from app.social.models import Channel


@dataclass(frozen=True)
class ChannelSpec:
    max_length: int
    # Hard platform limit for hashtags; None if the platform sets none.
    max_hashtags: int | None


CHANNEL_SPECS: dict[Channel, ChannelSpec] = {
    Channel.INSTAGRAM_POST: ChannelSpec(max_length=2200, max_hashtags=30),
    Channel.FACEBOOK: ChannelSpec(max_length=63206, max_hashtags=None),
    Channel.LINKEDIN: ChannelSpec(max_length=3000, max_hashtags=None),
}
