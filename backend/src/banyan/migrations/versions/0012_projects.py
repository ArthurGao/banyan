"""Projects group topics (design §4, 2026-12-03); a topic belongs to at most one.

Runs on both dialects (after SQLITE_BASELINE): the topic column goes in through a batch
operation, which SQLite carries out by copying the table.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-03 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("topics") as batch:
        batch.add_column(sa.Column("project_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "fk_topics_project_id", "projects", ["project_id"], ["id"], ondelete="SET NULL"
        )
        batch.create_index("ix_topics_project_id", ["project_id"])


def downgrade() -> None:
    with op.batch_alter_table("topics") as batch:
        batch.drop_index("ix_topics_project_id")
        batch.drop_constraint("fk_topics_project_id", type_="foreignkey")
        batch.drop_column("project_id")
    op.drop_table("projects")
