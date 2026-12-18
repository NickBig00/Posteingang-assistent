"""Several mailboxes: mailbox name on each inbox item, cut-off date per mailbox (M15).

Optional column and a new table; existing items keep None (uploads, samples, older fetches).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-18 10:05:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A plain ADD COLUMN: no table rebuild needed for an optional column.
    op.add_column(
        "inboxitem",
        sa.Column("mailbox", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )
    op.create_index("ix_inboxitem_mailbox", "inboxitem", ["mailbox"], unique=False)
    op.create_table(
        "imapmailboxstate",
        sa.Column("mailbox", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("name", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("since", sa.Date(), nullable=False),
        sa.Column("first_fetch_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("mailbox"),
    )


def downgrade() -> None:
    op.drop_table("imapmailboxstate")
    op.drop_index("ix_inboxitem_mailbox", table_name="inboxitem")
    with op.batch_alter_table("inboxitem", schema=None) as batch_op:
        batch_op.drop_column("mailbox")
