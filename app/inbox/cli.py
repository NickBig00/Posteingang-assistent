"""Inbox commands of the command line interface (entry point: `python -m app.cli`)."""

import argparse
import sys
from pathlib import Path

from sqlmodel import Session

from app.core.config import app_title
from app.core.db import engine
from app.core.db_cli import check_schema
from app.core.llm.factory import get_provider
from app.core.logging_config import setup_logging
from app.core.production import demo_features_enabled
from app.core.profiles import active_profile_key
from app.core.storage import storage_dir
from app.inbox.corrections import correction_report, render_report_lines
from app.inbox.evaluation import evaluate, write_report
from app.inbox.ingest.imap import (
    ImapNotConfiguredError,
    fetch_all_mailboxes,
    imap_configs_from_env,
    report_lines,
)
from app.inbox.ingest.service import import_samples, samples_dir_for
from app.inbox.llm.client import LLMClient
from app.inbox.models import ItemStatus
from app.inbox.pipeline import process_new_items
from app.inbox.profiles import load_active_profile
from app.inbox.pseudonymization_eval import (
    DEFAULT_CASES,
    evaluate_pseudonymization,
    load_cases,
    write_pseudonymization_report,
)
from app.inbox.retention import purge_expired
from app.inbox.rules import validate_profile_rules


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli", description=app_title())
    commands = parser.add_subparsers(dest="command", required=True)
    import_cmd = commands.add_parser("import-samples", help="Beispieldaten importieren")
    import_cmd.add_argument("--dir", type=Path, default=None)
    commands.add_parser("process", help="Neue Eingänge klassifizieren und extrahieren")
    commands.add_parser(
        "fetch-mail", help="Neue E-Mails aus den konfigurierten Postfächern abrufen"
    )
    commands.add_parser("purge", help="Eingänge nach Ablauf der Aufbewahrungsfrist löschen")
    commands.add_parser(
        "corrections", help="Korrekturen der Einstufung auswerten (Kategorie, Ton, Zuständigkeit)"
    )
    eval_cmd = commands.add_parser("evaluate", help="Pipeline gegen labels.json messen")
    eval_cmd.add_argument("--samples", type=Path, default=None)
    eval_cmd.add_argument("--out", type=Path, default=Path("docs/evaluation"))
    pseudo_cmd = commands.add_parser(
        "evaluate-pseudonymization", help="Pseudonymisierung gegen den Testsatz messen"
    )
    pseudo_cmd.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    pseudo_cmd.add_argument("--out", type=Path, default=Path("docs/evaluation"))
    args = parser.parse_args(argv)
    setup_logging()

    if args.command == "evaluate-pseudonymization":
        pseudo_report = evaluate_pseudonymization(load_cases(args.cases))
        markdown_path, _ = write_pseudonymization_report(pseudo_report, args.out, args.cases)
        total = pseudo_report.total
        print(
            f"Erkennungsrate {total.detection_rate:.1%}, Fehlalarme {total.false_alarms} "
            f"– Bericht: {markdown_path}"
        )
        return 0

    if args.command == "evaluate":
        profile = load_active_profile()
        validate_profile_rules(profile)
        client = LLMClient(get_provider())
        samples = args.samples or samples_dir_for(profile.key)
        report = evaluate(profile, client, samples)
        markdown, _ = write_report(report, args.out)
        print(
            f"Genauigkeit {report.accuracy:.1%}, Feld-Trefferquote {report.field_hit_rate:.1%} "
            f"– Bericht: {markdown}"
        )
        return 0

    if not check_schema(engine):
        return 1
    with Session(engine) as session:
        if args.command == "import-samples" and not demo_features_enabled():
            print("Beispieldaten sind im Produktivbetrieb nicht verfügbar.", file=sys.stderr)
            return 1
        if args.command == "import-samples":
            summary = import_samples(session, args.dir or samples_dir_for(active_profile_key()))
            print(
                f"{summary.imported} Eingänge importiert, {summary.skipped} bereits vorhanden, "
                f"{summary.members_seeded} Mitglieder angelegt."
            )
        elif args.command == "fetch-mail":
            try:
                configs = imap_configs_from_env()
            except ImapNotConfiguredError as error:
                print(f"IMAP-Konfiguration ungültig: {error}", file=sys.stderr)
                return 1
            if not configs:
                print("Kein IMAP-Postfach konfiguriert (IMAP_HOST fehlt).")
                return 1
            report = fetch_all_mailboxes(session, configs, storage_dir())
            print(f"{report.imported} neue E-Mails abgerufen.")
            for line in report_lines(report):
                print(f"- {line}")
            if report.failed:
                return 1
        elif args.command == "purge":
            summary = purge_expired(session)
            print(
                f"{len(summary.deleted_item_ids)} Eingänge gelöscht "
                f"(eingegangen vor {summary.cutoff:%d.%m.%Y %H:%M} UTC)."
            )
        elif args.command == "corrections":
            profile = load_active_profile()
            for line in render_report_lines(correction_report(session, profile), profile):
                print(line)
        elif args.command == "process":
            client = LLMClient(get_provider())
            profile = load_active_profile()
            validate_profile_rules(profile)
            results = process_new_items(session, profile, client)
            review = sum(r.status == ItemStatus.NEEDS_MANUAL_REVIEW for r in results)
            print(
                f"{len(results)} Eingänge verarbeitet, davon {review} zur manuellen Prüfung "
                f"(Anbieter: {client.provider.name})."
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
