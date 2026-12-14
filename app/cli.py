"""Command line interface: `uv run python -m app.cli <command>`.

Database commands start with `db-`, account commands with `user-`, commands of the social
media module with `social-`; all others belong to the inbox.
"""

import sys

from app.core.cli import COMMANDS as USER_COMMANDS
from app.core.cli import main as user_main
from app.core.db_cli import COMMANDS as DB_COMMANDS
from app.core.db_cli import main as db_main
from app.inbox.cli import main as inbox_main
from app.social.cli import COMMANDS as SOCIAL_COMMANDS
from app.social.cli import main as social_main
from app.social.post_image import migrate_briefing_images

IMAGE_MODELS_COMMAND = "image-models"


def image_models() -> int:
    """Print the image models of the OpenAI account (for `IMAGE_MODEL`)."""
    from app.core.images.base import ImageError  # noqa: PLC0415 - only for this command
    from app.core.images.openai_provider import list_image_models  # noqa: PLC0415
    from app.core.provider_errors import ProviderConfigError  # noqa: PLC0415

    try:
        models = list_image_models()
    except (ImageError, ProviderConfigError) as error:
        print(error, file=sys.stderr)
        return 1
    print("\n".join(models) if models else "Keine Bildmodelle gefunden.")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args and args[0] == IMAGE_MODELS_COMMAND:
        return image_models()
    if args and args[0] in DB_COMMANDS:
        # Data steps that used to run at every start (U6 image move), now once in db-adopt.
        return db_main(args, data_steps=[migrate_briefing_images])
    if args and args[0] in USER_COMMANDS:
        return user_main(args)
    if args and args[0] in SOCIAL_COMMANDS:
        return social_main(args)
    return inbox_main(args)


if __name__ == "__main__":
    raise SystemExit(main())
