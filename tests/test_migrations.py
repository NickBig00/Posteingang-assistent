"""Database migrations with Alembic and the takeover of old demo databases (ROADMAP_pilot P2)."""

import os
from datetime import datetime
from pathlib import Path

import pytest
from alembic import command
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import Engine, inspect, text
from sqlalchemy.exc import DatabaseError, IntegrityError
from sqlmodel import Session, SQLModel, select

import app.main as main_module
from app.core import db_cli
from app.core.audit import write_audit_entry
from app.core.cli import main as user_main
from app.core.db import make_engine
from app.core.legacy_db import AdoptionError, adopt_legacy_database, schema_differences
from app.core.migrations import (
    BASELINE_REVISION,
    MIGRATIONS_DIR,
    SchemaNotCurrentError,
    SchemaState,
    alembic_config,
    current_revision,
    head_revision,
    migrate,
    require_current_schema,
    schema_state,
)
from app.core.models import AuditEntry
from app.core.users import Role, User
from app.inbox.models import (
    ImapMailboxState,
    ImapProcessedUid,
    InboxItem,
    ItemSource,
    ItemStatus,
)
from tests.conftest import TEST_PASSWORD_HASH


def _engine(tmp_path: Path, name: str = "db.sqlite") -> Engine:
    return make_engine(f"sqlite:///{tmp_path / name}")


def _add_data(engine: Engine) -> None:
    # Plain SQL for the inbox item: the model may already have columns that a database on
    # an older revision does not have yet (e.g. `mailbox` from 0004).
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO inboxitem (source, received_at, raw_content_ref, status, text) "
                "VALUES (:source, :received_at, :ref, :status, :text)"
            ),
            {
                "source": ItemSource.SAMPLE.name,
                "received_at": "2026-11-02 09:00:00.000000",
                "ref": "samples/fiktiv.eml",
                "status": ItemStatus.NEW.name,
                "text": "Fiktive Anfrage",
            },
        )
    with Session(engine) as session:
        session.add(
            User(username="erika.muster", password_hash=TEST_PASSWORD_HASH, role=Role.EDITOR)
        )
        session.commit()
        write_audit_entry(session, step="classify", model="fake", input_text="x", duration_ms=1)


def _assert_data(engine: Engine) -> None:
    with engine.connect() as connection:
        texts = connection.execute(text("SELECT text FROM inboxitem")).scalars().all()
    assert texts == ["Fiktive Anfrage"]
    with Session(engine) as session:
        assert session.exec(select(User)).one().username == "erika.muster"
        assert session.exec(select(AuditEntry)).one().step == "classify"


def _audit_is_protected(engine: Engine) -> bool:
    try:
        with engine.begin() as connection:
            connection.execute(text("UPDATE auditentry SET step = 'manipuliert'"))
    except DatabaseError:
        return True
    return False


# --- new database from migrations ---


def test_empty_database_is_created_from_the_migrations(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    assert schema_state(engine) == SchemaState.EMPTY

    migrate(engine)

    assert schema_state(engine) == SchemaState.CURRENT
    assert current_revision(engine) == head_revision(engine)
    tables = set(inspect(engine).get_table_names())
    assert {"auditentry", "inboxitem", "briefing", "postdraft", "user", "loginsession"} <= tables


def test_migrations_match_the_models(tmp_path: Path) -> None:
    """Guard for the rule in CLAUDE.md: every change of the data model needs a migration."""
    engine = _engine(tmp_path)
    migrate(engine)
    assert schema_differences(engine) == []


def test_audit_protection_is_part_of_the_migrations(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    migrate(engine)
    _add_data(engine)
    assert _audit_is_protected(engine)
    with pytest.raises(DatabaseError), engine.begin() as connection:
        connection.execute(text("DELETE FROM auditentry"))


def test_upgrade_twice_changes_nothing(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    migrate(engine)
    _add_data(engine)
    migrate(engine)
    _assert_data(engine)


def test_baseline_is_the_only_root(tmp_path: Path) -> None:
    script = ScriptDirectory.from_config(alembic_config(_engine(tmp_path)))
    assert list(script.get_bases()) == [BASELINE_REVISION]


# --- data survives a migration ---

EXTRA_MIGRATION = """
import sqlalchemy as sa
from alembic import op

revision = "9999_test"
down_revision = "{head}"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("inboxitem") as batch_op:
        batch_op.add_column(sa.Column("test_note", sa.String(), nullable=True))
    with op.batch_alter_table("member") as batch_op:
        batch_op.alter_column("name", existing_type=sa.String(), nullable=True)


def downgrade() -> None:
    pass
"""


def test_data_is_kept_when_a_later_migration_rebuilds_tables(tmp_path: Path) -> None:
    """A later migration (here a test revision that adds a column and rebuilds a table)."""
    engine = _engine(tmp_path)
    migrate(engine)
    _add_data(engine)
    versions = tmp_path / "versions"
    versions.mkdir()
    (versions / "9999_test.py").write_text(EXTRA_MIGRATION.format(head=head_revision(engine)))
    config = alembic_config(engine)
    config.set_main_option("path_separator", "os")
    config.set_main_option(
        "version_locations", os.pathsep.join([str(MIGRATIONS_DIR / "versions"), str(versions)])
    )

    command.upgrade(config, "head")

    _assert_data(engine)
    assert "test_note" in {c["name"] for c in inspect(engine).get_columns("inboxitem")}
    assert _audit_is_protected(engine)
    # The application code does not know this revision: it refuses to work on the database.
    assert schema_state(engine) == SchemaState.UNKNOWN


def test_imap_uid_marker_migration_keeps_data(tmp_path: Path) -> None:
    """M14: 0003 adds the UID marker to a database on 0002 and can be rolled back."""
    engine = _engine(tmp_path)
    migrate(engine, "0002")
    _add_data(engine)
    assert "imapprocesseduid" not in inspect(engine).get_table_names()

    migrate(engine, "0003")

    _assert_data(engine)
    assert _audit_is_protected(engine)
    with Session(engine) as session:
        big = 2**32 - 1  # largest IMAP UID / UIDVALIDITY
        session.add(ImapProcessedUid(mailbox="m", uidvalidity=big, uid=big))
        session.commit()
        assert session.exec(select(ImapProcessedUid)).one().uid == big
        session.add(ImapProcessedUid(mailbox="m", uidvalidity=big, uid=big))
        with pytest.raises(IntegrityError):
            session.commit()

    command.downgrade(alembic_config(engine), "0002")

    assert "imapprocesseduid" not in inspect(engine).get_table_names()
    _assert_data(engine)


def test_multiple_mailboxes_migration_keeps_data(tmp_path: Path) -> None:
    """M15: 0004 adds the mailbox column and the cut-off state and can be rolled back."""
    engine = _engine(tmp_path)
    migrate(engine, "0003")
    _add_data(engine)

    migrate(engine, "0004")

    _assert_data(engine)
    assert _audit_is_protected(engine)
    with Session(engine) as session:
        assert {i.mailbox for i in session.exec(select(InboxItem)).all()} == {None}
        session.add(ImapMailboxState(mailbox="m", name="info", since=datetime(2026, 12, 1).date()))
        session.commit()
        assert session.exec(select(ImapMailboxState)).one().name == "info"

    command.downgrade(alembic_config(engine), "0003")

    assert "imapmailboxstate" not in inspect(engine).get_table_names()
    assert "mailbox" not in {c["name"] for c in inspect(engine).get_columns("inboxitem")}
    _assert_data(engine)
    assert _audit_is_protected(engine)


def test_classification_category_migration_keeps_data(tmp_path: Path) -> None:
    """M19: 0005 adds category, subcategory and tone and can be rolled back."""
    engine = _engine(tmp_path)
    migrate(engine, "0004")
    _add_data(engine)

    migrate(engine, "0005")

    _assert_data(engine)
    assert _audit_is_protected(engine)
    columns = {c["name"] for c in inspect(engine).get_columns("classification")}
    assert {"category", "subcategory", "tone"} <= columns

    command.downgrade(alembic_config(engine), "0004")

    columns = {c["name"] for c in inspect(engine).get_columns("classification")}
    assert not {"category", "subcategory", "tone"} & columns
    _assert_data(engine)
    assert _audit_is_protected(engine)


# --- schema check at start-up and in the CLI ---


def test_schema_states_and_messages(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    with pytest.raises(SchemaNotCurrentError, match="db-upgrade"):
        require_current_schema(engine)

    migrate(engine)
    require_current_schema(engine)

    command.downgrade(alembic_config(engine), "base")
    assert schema_state(engine) == SchemaState.OUTDATED
    with pytest.raises(SchemaNotCurrentError, match="nicht auf dem aktuellen Stand"):
        require_current_schema(engine)

    legacy = _engine(tmp_path, "alt.sqlite")
    SQLModel.metadata.create_all(legacy)
    assert schema_state(legacy) == SchemaState.LEGACY
    with pytest.raises(SchemaNotCurrentError, match="db-adopt"):
        require_current_schema(legacy)


def test_app_does_not_start_on_an_outdated_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _engine(tmp_path)
    monkeypatch.setattr(main_module, "engine", engine)

    with pytest.raises(SchemaNotCurrentError), TestClient(main_module.create_app()):
        pass

    migrate(engine)
    with TestClient(main_module.create_app()) as client:
        assert client.get("/health").status_code == 200
    # Start-up no longer patches the schema.
    assert schema_state(engine) == SchemaState.CURRENT


def test_other_commands_refuse_a_database_that_is_not_current(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import app.core.cli as user_cli

    monkeypatch.setattr(user_cli, "engine", _engine(tmp_path))
    assert user_main(["user-list"]) == 1
    assert "db-upgrade" in capsys.readouterr().err


def test_cli_creates_and_reports_the_database(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    engine = _engine(tmp_path)

    assert db_cli.main(["db-status"], engine=engine) == 0
    assert "leer" in capsys.readouterr().out
    assert db_cli.main(["db-upgrade"], engine=engine) == 0
    assert f"Revision {head_revision(engine)}" in capsys.readouterr().out
    assert db_cli.main(["db-status"], engine=engine) == 0
    assert "aktuell" in capsys.readouterr().out
    assert db_cli.main(["db-adopt"], engine=engine) == 1
    assert "Keine Übernahme nötig" in capsys.readouterr().err


# --- takeover of demo databases from before Alembic ---


def _legacy_database(tmp_path: Path) -> Engine:
    """A demo database as the start-up code created it before P2, missing newer parts."""
    engine = _engine(tmp_path, "alt.sqlite")
    SQLModel.metadata.create_all(engine)
    _add_data(engine)
    with engine.begin() as connection:
        connection.execute(text("ALTER TABLE postdraft DROP COLUMN external_scheduled_by"))
        connection.execute(text("DROP TABLE carouselcheck"))
    return engine


def test_legacy_database_is_adopted_with_its_data(tmp_path: Path) -> None:
    engine = _legacy_database(tmp_path)
    steps: list[str] = []

    report = adopt_legacy_database(engine, [lambda _session: steps.append("u6")])

    assert report.revision == head_revision(engine)
    assert "postdraft.external_scheduled_by" in report.added_columns
    assert steps == ["u6"]
    assert schema_state(engine) == SchemaState.CURRENT
    assert "carouselcheck" in inspect(engine).get_table_names()
    assert schema_differences(engine) == []
    assert _audit_is_protected(engine)
    _assert_data(engine)
    # From now on only migrations: an upgrade keeps everything.
    migrate(engine)
    _assert_data(engine)


def test_adoption_is_refused_for_new_or_migrated_databases(tmp_path: Path) -> None:
    engine = _engine(tmp_path)
    with pytest.raises(AdoptionError):
        adopt_legacy_database(engine)
    migrate(engine)
    with pytest.raises(AdoptionError):
        adopt_legacy_database(engine)


def test_adoption_does_not_mark_a_database_it_could_not_fix(tmp_path: Path) -> None:
    engine = _legacy_database(tmp_path)
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE fremde_tabelle (id INTEGER PRIMARY KEY)"))

    with pytest.raises(AdoptionError, match="nicht als migriert markiert"):
        adopt_legacy_database(engine)

    assert schema_state(engine) == SchemaState.LEGACY


def test_cli_adopts_a_legacy_database(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    engine = _legacy_database(tmp_path)

    assert db_cli.main(["db-upgrade"], engine=engine) == 1
    assert "db-adopt" in capsys.readouterr().err
    assert db_cli.main(["db-adopt"], engine=engine) == 0
    assert "übernommen" in capsys.readouterr().out
    assert schema_state(engine) == SchemaState.CURRENT
