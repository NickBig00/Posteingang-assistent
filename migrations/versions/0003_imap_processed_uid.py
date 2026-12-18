"""IMAP fetch: remember handled messages by UID instead of setting the Seen flag (M14).

New table only; existing data is not touched.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-18 09:41:45.689787
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "imapprocesseduid",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("mailbox", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("uidvalidity", sa.BigInteger(), nullable=False),
        sa.Column("uid", sa.BigInteger(), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("mailbox", "uidvalidity", "uid", name="uq_imap_processed_uid"),
    )
    op.create_index("ix_imapprocesseduid_mailbox", "imapprocesseduid", ["mailbox"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_imapprocesseduid_mailbox", table_name="imapprocesseduid")
    op.drop_table("imapprocesseduid")
