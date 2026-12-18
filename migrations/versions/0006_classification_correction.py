"""Corrections of the categorisation by a person (M20).

New table; no existing data changes. Corrections hold only profile keys, no text.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-18 17:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "classificationcorrection",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("item_id", sa.Integer(), nullable=True),
        sa.Column("classification_id", sa.Integer(), nullable=True),
        sa.Column(
            "field",
            sa.Enum("CATEGORY", "SUBCATEGORY", "TONE", "RESPONSIBLE", name="correctionfield"),
            nullable=False,
        ),
        sa.Column("suggested_value", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("corrected_value", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("superseded", sa.Boolean(), nullable=False),
        sa.Column("suggested_category", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("profile_key", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_classificationcorrection_classification_id",
        "classificationcorrection",
        ["classification_id"],
        unique=False,
    )
    op.create_index(
        "ix_classificationcorrection_item_id",
        "classificationcorrection",
        ["item_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_classificationcorrection_item_id", table_name="classificationcorrection")
    op.drop_index(
        "ix_classificationcorrection_classification_id", table_name="classificationcorrection"
    )
    op.drop_table("classificationcorrection")
