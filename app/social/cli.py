"""Social media commands of the command line interface (entry point: `python -m app.cli`)."""

import argparse
import sys
from pathlib import Path

from sqlmodel import Session

from app.core.db import engine
from app.core.db_cli import check_schema
from app.core.llm.factory import get_provider
from app.core.logging_config import setup_logging
from app.core.provider_errors import ProviderConfigError
from app.social.evaluation import evaluate_social, write_report
from app.social.llm.client import SocialLLMClient
from app.social.profiles import load_social_config
from app.social.publishing.base import PublishingError
from app.social.publishing.postproxy import PostproxyProvider
from app.social.retention import purge_expired

COMMANDS = ("social-evaluate", "social-purge", "social-accounts")


def list_accounts() -> int:
    """Connected accounts of Postproxy with the ids for the environment file."""
    try:
        provider = PostproxyProvider()
        for account in provider.accounts():
            print(f"{account.platform}: {account.name} · Profil-ID {account.id} ({account.status})")
            if account.platform == "facebook":
                for page in provider.pages(account.id):
                    print(f"  Seite: {page.name} · Seiten-ID {page.id}")
    except (PublishingError, ProviderConfigError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli", description="Social-Media-Modul")
    commands = parser.add_subparsers(dest="command", required=True)
    eval_cmd = commands.add_parser(
        "social-evaluate", help="Social-Media-Entwürfe und Prüfungen gegen Labels messen"
    )
    eval_cmd.add_argument("--samples", type=Path, default=None)
    eval_cmd.add_argument("--out", type=Path, default=Path("docs/evaluation"))
    commands.add_parser(
        "social-purge", help="Abgeschlossene Briefings nach Ablauf der Aufbewahrungsfrist löschen"
    )
    commands.add_parser(
        "social-accounts", help="Bei Postproxy verbundene Konten mit ihren IDs anzeigen"
    )
    args = parser.parse_args(argv)
    setup_logging()

    if args.command == "social-accounts":
        return list_accounts()

    if args.command == "social-purge":
        if not check_schema(engine):
            return 1
        with Session(engine) as session:
            summary = purge_expired(session)
        print(
            f"{len(summary.deleted_briefing_ids)} Briefings gelöscht "
            f"(letzte Aktivität vor {summary.cutoff:%d.%m.%Y %H:%M} UTC)."
        )
        return 0

    config = load_social_config()
    report = evaluate_social(config, SocialLLMClient(get_provider()), args.samples)
    markdown, _, drafts = write_report(report, args.out)
    print(
        f"Fakten {report.facts_rate:.1%}, Längen {report.length_rate:.1%}, "
        f"Gesundheitsversprechen erkannt {report.health.recall:.1%}, "
        f"Personen erkannt {report.persons.recall:.1%} – Bericht: {markdown}, "
        f"Entwürfe: {drafts}"
    )
    return 0
