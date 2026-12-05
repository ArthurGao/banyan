"""Chat import, stage I2 (design §15): segments, draft topics and nodes, knowledge cards; nodes of
origin `import`, branches of kind `imported` (with the segment they came from), the three import
job kinds, and usage rows tied to an import run.

Runs on both dialects (after SQLITE_BASELINE). The enum CHECKs are dropped and made again in batch
operations, as in 0013. A downgrade fails while any row uses a value this revision added: delete
those rows first; nothing is rewritten.

Revision ID: 0015
Revises: 0014
Create Date: 2026-12-05 20:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0015"
down_revision: str | None = "0014"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")
_ORIGINS = ("outline", "user", "prerequisite", "question")
_KINDS = ("main", "question")
_JOBS = (
    "node_explain",
    "collection_ensure",
    "kb_propose",
    "kb_feedback",
    "kb_deprecate",
    "notes_update",
    "episode_submit",
    "export_render",
    "branch_compress",
)
_NEW = {
    ("nodes", "origin", "node_origin"): (_ORIGINS, ("import",)),
    ("branches", "kind", "branch_kind"): (_KINDS, ("imported",)),
    ("jobs", "kind", "job_kind"): (_JOBS, ("import_segment", "import_group", "import_apply")),
}
_LANGUAGES = ("zh", "en", "mixed")
_CARD = ("draft", "pending", "accepted", "rejected", "proposed", "failed")


def _check(table: str, column: str, name: str, values: Sequence[str]) -> None:
    listed = ", ".join(f"'{v}'" for v in values)
    with op.batch_alter_table(table) as batch:
        batch.drop_constraint(name, type_="check")
        batch.create_check_constraint(name, f"{column} IN ({listed})")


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


def _run_fk() -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(["run_id"], ["import_runs.id"], ondelete="CASCADE")


def upgrade() -> None:
    for (table, column, name), (before, added) in _NEW.items():
        _check(table, column, name, (*before, *added))
    op.create_table(
        "import_segments",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("conversation_id", sa.Uuid(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("turn_from", sa.Integer(), nullable=False),
        sa.Column("turn_to", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("learning", sa.Boolean(), nullable=False),
        sa.Column("segment_failed", sa.Boolean(), nullable=False),
        sa.Column("placement", _JSON, nullable=True),
        sa.Column("branch_id", sa.Uuid(), nullable=True),
        *_stamps(),
        sa.PrimaryKeyConstraint("id"),
        _run_fk(),
        sa.ForeignKeyConstraint(
            ["conversation_id"], ["import_conversations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["branch_id"], ["branches.id"], ondelete="SET NULL", name="fk_import_segments_branch_id"
        ),
        sa.UniqueConstraint(
            "run_id", "conversation_id", "seq", name="uq_import_segments_run_conv_seq"
        ),
    )
    op.create_index("ix_import_segments_run_id", "import_segments", ["run_id"])
    op.create_table(
        "import_drafts",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=40), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("language", _enum(_LANGUAGES, "topic_language"), nullable=False),
        *_stamps(),
        sa.PrimaryKeyConstraint("id"),
        _run_fk(),
        sa.UniqueConstraint("run_id", "key", name="uq_import_drafts_run_key"),
    )
    op.create_table(
        "import_draft_nodes",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=40), nullable=False),
        sa.Column("draft_topic_key", sa.String(length=40), nullable=True),
        sa.Column("topic_id", sa.Uuid(), nullable=True),
        sa.Column("parent_key", sa.String(length=40), nullable=True),
        sa.Column("parent_node_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        *_stamps(),
        sa.PrimaryKeyConstraint("id"),
        _run_fk(),
        sa.ForeignKeyConstraint(
            ["topic_id"], ["topics.id"], ondelete="CASCADE", name="fk_import_draft_nodes_topic_id"
        ),
        sa.ForeignKeyConstraint(
            ["parent_node_id"],
            ["nodes.id"],
            ondelete="CASCADE",
            name="fk_import_draft_nodes_parent_node_id",
        ),
        sa.UniqueConstraint("run_id", "key", name="uq_import_draft_nodes_run_key"),
        sa.CheckConstraint(
            "(draft_topic_key IS NULL) <> (topic_id IS NULL)", name="ck_import_draft_nodes_topic"
        ),
        sa.CheckConstraint(
            "NOT (parent_key IS NOT NULL AND parent_node_id IS NOT NULL)",
            name="ck_import_draft_nodes_parent",
        ),
    )
    op.create_table(
        "import_cards",
        sa.Column("segment_id", sa.Uuid(), nullable=False),
        sa.Column("topic_id", sa.Uuid(), nullable=True),
        sa.Column("node_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("content_md", sa.Text(), nullable=False),
        sa.Column("status", _enum(_CARD, "import_card_status"), nullable=False),
        sa.Column("edited", sa.Boolean(), nullable=False),
        sa.Column("proposed_entry_id", sa.String(length=200), nullable=True),
        *_stamps(),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["segment_id"], ["import_segments.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["topic_id"], ["topics.id"], ondelete="SET NULL", name="fk_import_cards_topic_id"
        ),
        sa.ForeignKeyConstraint(
            ["node_id"], ["nodes.id"], ondelete="SET NULL", name="fk_import_cards_node_id"
        ),
    )
    op.create_index("ix_import_cards_segment_id", "import_cards", ["segment_id"])
    with op.batch_alter_table("branches") as batch:
        batch.add_column(sa.Column("import_segment_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "branches_import_segment_id_fkey",
            "import_segments",
            ["import_segment_id"],
            ["id"],
            ondelete="SET NULL",
        )
    with op.batch_alter_table("usage_log") as batch:
        batch.add_column(sa.Column("import_run_id", sa.Uuid(), nullable=True))
        batch.create_foreign_key(
            "usage_log_import_run_id_fkey",
            "import_runs",
            ["import_run_id"],
            ["id"],
            ondelete="SET NULL",
        )
    where = sa.text("import_run_id IS NOT NULL")
    op.create_index(
        "ix_usage_log_import_run",
        "usage_log",
        ["import_run_id"],
        postgresql_where=where,
        sqlite_where=where,
    )


def downgrade() -> None:
    # Checked before any batch: a batch that fails on SQLite leaves its temporary table behind.
    bind = op.get_bind()
    for (table, column, _), (_, added) in _NEW.items():
        listed = ", ".join(f"'{v}'" for v in added)
        count = bind.scalar(sa.text(f"SELECT count(*) FROM {table} WHERE {column} IN ({listed})"))
        if count:
            raise RuntimeError(
                f"{count} row(s) of {table} use {listed}; delete them before downgrading below 0015"
            )
    op.drop_index("ix_usage_log_import_run", table_name="usage_log")
    with op.batch_alter_table("usage_log") as batch:
        batch.drop_constraint("usage_log_import_run_id_fkey", type_="foreignkey")
        batch.drop_column("import_run_id")
    with op.batch_alter_table("branches") as batch:
        batch.drop_constraint("branches_import_segment_id_fkey", type_="foreignkey")
        batch.drop_column("import_segment_id")
    op.drop_index("ix_import_cards_segment_id", table_name="import_cards")
    op.drop_table("import_cards")
    op.drop_table("import_draft_nodes")
    op.drop_table("import_drafts")
    op.drop_index("ix_import_segments_run_id", table_name="import_segments")
    op.drop_table("import_segments")
    for (table, column, name), (before, _) in _NEW.items():
        _check(table, column, name, before)
