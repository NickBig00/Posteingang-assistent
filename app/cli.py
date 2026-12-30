"""Command line interface: `uv run python -m app.cli <command>`.

Database commands start with `db-`, account commands with `user-`, commands of the social
media module with `social-`; all others belong to the inbox.
"""

import sys

from app.core.backup_cli import COMMANDS as BACKUP_COMMANDS
from app.core.backup_cli import main as backup_main
from app.core.cli import COMMANDS as USER_COMMANDS
from app.core.cli import main as user_main
from app.core.db_cli import COMMANDS as DB_COMMANDS
from app.core.db_cli import main as db_main
from app.inbox.cli import main as inbox_main
from app.social.cli import COMMANDS as SOCIAL_COMMANDS
from app.social.cli import main as social_main
from app.social.post_image import migrate_briefing_images
from app.social.publishing.factory import publishing_problems

IMAGE_MODELS_COMMAND = "image-models"
CONFIG_CHECK_COMMAND = "config-check"


def config_check() -> int:
    """Check the production settings without starting the app (only variable names shown)."""
    from app.core.config import ModuleConfigError, enabled_modules  # noqa: PLC0415
    from app.core.production import is_production, production_problems  # noqa: PLC0415
    from app.main import MODULES  # noqa: PLC0415 - only for this command

    try:
        modules = enabled_modules(list(MODULES))
    except ModuleConfigError as error:
        print(error, file=sys.stderr)
        return 1
    social_problems = publishing_problems(production=True) if "social" in modules else []
    problems = production_problems(modules, social_problems)
    mode = "Produktivbetrieb" if is_production() else "Entwicklung (APP_ENV nicht production)"
    if problems:
        print(f"Betriebsart: {mode}. Für den Produktivbetrieb fehlt noch:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print(
        f"Betriebsart: {mode}. Produktivkonfiguration vollständig (Module: {', '.join(modules)})."
    )
    return 0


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
    if args and args[0] == CONFIG_CHECK_COMMAND:
        return config_check()
    if args and args[0] == IMAGE_MODELS_COMMAND:
        return image_models()
    if args and args[0] in BACKUP_COMMANDS:
        return backup_main(args)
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
