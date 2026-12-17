"""Briefing: call to action chosen per post (ENTSCHEIDUNGEN 8.2).

Optional column; existing briefings keep None and use the area's default as before.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-17 21:50:13.217214
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A plain ADD COLUMN: no table rebuild needed for an optional column.
    op.add_column(
        "briefing",
        sa.Column("call_to_action", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("briefing", schema=None) as batch_op:
        batch_op.drop_column("call_to_action")
