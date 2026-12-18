"""Overview categorisation: category, subcategory and tone on each classification (M19).

Optional columns; existing classifications keep None (shown as "nicht eingestuft").

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-18 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COLUMNS = ("category", "subcategory", "tone")


def upgrade() -> None:
    # Plain ADD COLUMN: no table rebuild needed for optional columns.
    for name in _COLUMNS:
        op.add_column(
            "classification",
            sa.Column(name, sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        )


def downgrade() -> None:
    with op.batch_alter_table("classification", schema=None) as batch_op:
        for name in reversed(_COLUMNS):
            batch_op.drop_column(name)
