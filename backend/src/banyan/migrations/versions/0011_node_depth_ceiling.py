"""Nodes may be four levels deep; BANYAN_OUTLINE_MAX_LEVELS (3 or 4) sets the limit the app keeps
(design §4).

Runs on both dialects (after SQLITE_BASELINE): a batch operation, which SQLite carries out by
copying the table. A downgrade fails while any node is on the fourth level: move or delete those
nodes first.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-03 10:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ceiling(depth: int) -> None:
    with op.batch_alter_table("nodes") as batch:
        batch.drop_constraint("node_depth", type_="check")
        batch.create_check_constraint("node_depth", f"depth BETWEEN 0 AND {depth}")


def upgrade() -> None:
    _ceiling(3)


def downgrade() -> None:
    _ceiling(2)
