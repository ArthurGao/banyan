"""Chat import, stage I1 (design §15): `import_runs` and `import_conversations`.

Runs on both dialects (after SQLITE_BASELINE): two new tables, no change to existing ones. JSON
columns are JSONB on PostgreSQL, the list of uuids `uuid[]` (portable types, models/types.py).

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-05 16:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0014"
down_revision: str | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
_UUIDS = sa.JSON().with_variant(postgresql.ARRAY(sa.Uuid()), "postgresql")
_PROVIDER = ("claude", "chatgpt")
_STATUS = (
    "parsed",
    "segmenting",
    "grouping",
    "review",
    "applying",
    "done",
    "cancelled",
    "paused",
    "budget_exhausted",
    "failed",
)


def _enum(values: Sequence[str], name: str) -> sa.Enum:
    return sa.Enum(*values, name=name, native_enum=False, create_constraint=True, length=32)


def _stamps() -> list[sa.Column[object]]:
    return [
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    ]


def upgrade() -> None:
    op.create_table(
        "import_runs",
        sa.Column("provider", _enum(_PROVIDER, "import_provider"), nullable=False),
        sa.Column("status", _enum(_STATUS, "import_run_status"), nullable=False),
        sa.Column("active", sa.Boolean(), nullable=True),
        sa.Column("conversation_ids", _UUIDS, nullable=False),
        sa.Column("items", _JSON, nullable=False),
        sa.Column("token_budget", sa.Integer(), nullable=False),
        sa.Column("estimate", _JSON, nullable=False),
        sa.Column("stats", _JSON, nullable=False),
        *_stamps(),
        sa.PrimaryKeyConstraint("id"),
        # An unfinished run is always counted by the unique index on `active`.
        sa.CheckConstraint(
            "(active IS NULL) = (status IN ('done', 'cancelled', 'failed'))"
            " AND (active IS NULL OR active)",
            name="ck_import_runs_active_matches_status",
        ),
    )
    op.create_index("uq_import_runs_one_active", "import_runs", ["active"], unique=True)
    op.create_table(
        "import_conversations",
        sa.Column("provider", _enum(_PROVIDER, "import_provider"), nullable=False),
        sa.Column("external_id", sa.String(length=200), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("turns", _JSON, nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("prefix_hash", sa.String(length=64), nullable=True),
        sa.Column("turns_imported", sa.Integer(), nullable=False),
        sa.Column("last_run_id", sa.Uuid(), nullable=True),
        *_stamps(),
        sa.ForeignKeyConstraint(
            ["last_run_id"],
            ["import_runs.id"],
            name="fk_import_conversations_last_run_id",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider", "external_id", name="uq_import_conversations_provider_external_id"
        ),
    )


def downgrade() -> None:
    op.drop_table("import_conversations")
    op.drop_index("uq_import_runs_one_active", table_name="import_runs")
    op.drop_table("import_runs")
