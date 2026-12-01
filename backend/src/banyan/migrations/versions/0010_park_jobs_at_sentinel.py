"""Jobs parked at PostgreSQL's 'infinity' move to the fixed sentinel `banyan.jobs.queue.PARKED`
(9999-12-31 UTC), which SQLite can store too (client edition).

PostgreSQL only: a SQLite database is created at this revision (`create_all` + stamp) and never
holds an 'infinity' row.

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-01 12:00:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

SENTINEL = "'9999-12-31 00:00:00+00'"


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(f"UPDATE jobs SET run_after = {SENTINEL} WHERE run_after = 'infinity'")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    op.execute(f"UPDATE jobs SET run_after = 'infinity' WHERE run_after = {SENTINEL}")
