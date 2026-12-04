"""A message's source may be `imported`: an explanation taken from an imported document
(design §4, §5.6).

`message_source` is a VARCHAR + CHECK on both dialects (`native_enum=False`), so the constraint is
dropped and made again in a batch operation, which SQLite carries out by copying the table. Runs on
both dialects (after SQLITE_BASELINE). A downgrade fails while any message is `imported`: delete
those messages (or their topics) first; their source is not rewritten.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-05 10:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_BEFORE = ("kb", "llm", "web", "mixed")


def _sources(values: Sequence[str]) -> None:
    listed = ", ".join(f"'{v}'" for v in values)
    with op.batch_alter_table("messages") as batch:
        batch.drop_constraint("message_source", type_="check")
        batch.create_check_constraint("message_source", f"source IN ({listed})")


def upgrade() -> None:
    _sources((*_BEFORE, "imported"))


def downgrade() -> None:
    # Checked before the batch: a batch that fails on SQLite leaves its temporary table behind.
    count = op.get_bind().scalar(sa.text("SELECT count(*) FROM messages WHERE source = 'imported'"))
    if count:
        raise RuntimeError(
            f"{count} imported message(s) exist; delete them before downgrading below 0013"
        )
    _sources(_BEFORE)
