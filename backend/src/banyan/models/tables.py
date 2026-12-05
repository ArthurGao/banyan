"""The learning tree, messages, usage and jobs (design §4). B2 adds generation_runs, node_notes and
exports."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, validates

from banyan.models.base import Base, enum_column, utcnow
from banyan.models.enums import (
    FINISHED_IMPORT,
    BranchKind,
    ErrorKind,
    ExplainMode,
    ExportStatus,
    Feedback,
    ImportCardStatus,
    ImportProvider,
    ImportRunStatus,
    JobKind,
    JobStatus,
    Language,
    Level,
    MessageRole,
    MessageStatus,
    NodeOrigin,
    NodeStatus,
    OutlineStatus,
    RunStatus,
    Source,
    TopicStatus,
)
from banyan.models.types import Json, NullableJson, StrList, UtcDateTime, UuidList

# The deepest depth the database accepts (four levels); BANYAN_OUTLINE_MAX_LEVELS sets the limit
# the outline is held to, 3 or 4 (design §4).
DEPTH_CEILING = 3


def partial_index(name: str, *columns: str, where: str, unique: bool = False) -> Index:
    """An index over the rows matching `where`, on PostgreSQL and SQLite alike: a SQLite index
    without its condition would be a full one (and a unique one would refuse valid rows)."""
    condition = text(where)
    return Index(name, *columns, unique=unique, postgresql_where=condition, sqlite_where=condition)


class Project(Base):
    """A group of topics (2026-12-03): Banyan's own, not a steward object; a topic in a project
    searches its fellow topics' knowledge before every topic's (design §6.2)."""

    __tablename__ = "projects"

    title: Mapped[str] = mapped_column(String(200))


class Topic(Base):
    __tablename__ = "topics"

    title: Mapped[str] = mapped_column(String(200))
    # Named: migration 0012's downgrade drops it on SQLite databases made by create_all too.
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("projects.id", ondelete="SET NULL", name="fk_topics_project_id"),
        index=True,
    )
    goal: Mapped[str | None] = mapped_column(Text)
    level: Mapped[Level] = mapped_column(enum_column(Level, "topic_level"), default=Level.BEGINNER)
    language: Mapped[Language] = mapped_column(
        enum_column(Language, "topic_language"), default=Language.EN
    )
    instructions: Mapped[str | None] = mapped_column(Text)
    steward_collection_id: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[TopicStatus] = mapped_column(
        enum_column(TopicStatus, "topic_status"), default=TopicStatus.ACTIVE
    )
    outline_status: Mapped[OutlineStatus] = mapped_column(
        enum_column(OutlineStatus, "outline_status"), default=OutlineStatus.DRAFT
    )
    explain_mode: Mapped[ExplainMode] = mapped_column(
        enum_column(ExplainMode, "explain_mode"), default=ExplainMode.MANUAL
    )
    research_sources: Mapped[list[dict[str, Any]]] = mapped_column(Json, default=list)


class Node(Base):
    __tablename__ = "nodes"
    __table_args__ = (
        CheckConstraint(f"depth BETWEEN 0 AND {DEPTH_CEILING}", name="node_depth"),
        Index("ix_nodes_topic_parent_position", "topic_id", "parent_id", "position"),
    )

    topic_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("topics.id", ondelete="CASCADE"))
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("nodes.id", ondelete="CASCADE")
    )
    position: Mapped[int] = mapped_column(Integer)
    depth: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str | None] = mapped_column(Text)
    status: Mapped[NodeStatus] = mapped_column(
        enum_column(NodeStatus, "node_status"), default=NodeStatus.NOT_STARTED
    )
    origin: Mapped[NodeOrigin] = mapped_column(
        enum_column(NodeOrigin, "node_origin"), default=NodeOrigin.OUTLINE
    )


class Branch(Base):
    __tablename__ = "branches"
    __table_args__ = (
        # At most one main branch (the explanation) per node (design §4).
        partial_index(
            "uq_branches_one_main_per_node",
            "node_id",
            unique=True,
            where="kind = 'main'",
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("nodes.id", ondelete="CASCADE"))
    kind: Mapped[BranchKind] = mapped_column(enum_column(BranchKind, "branch_kind"))
    title: Mapped[str] = mapped_column(String(300))
    closed_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    # A long branch's early turns, compressed (design §5.3), up to and including summary_through.
    summary_md: Mapped[str | None] = mapped_column(Text)
    summary_through: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("messages.id", ondelete="SET NULL", use_alter=True)
    )
    # The last message sent to steward in an episode (design §8.5): the next one starts after it.
    episode_through: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("messages.id", ondelete="SET NULL", use_alter=True)
    )
    # The chat-import segment an `imported` branch was built from (design §15).
    import_segment_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "import_segments.id",
            ondelete="SET NULL",
            name="branches_import_segment_id_fkey",
            use_alter=True,
        ),
    )


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        # One answer streams per branch at a time; a second POST is a 409 (design §9).
        partial_index(
            "uq_messages_one_streaming_per_branch",
            "branch_id",
            unique=True,
            where="status = 'streaming'",
        ),
        Index("ix_messages_branch_created", "branch_id", "created_at"),
        # Only web answers expire; retrieval asks which have (design §8.2).
        partial_index(
            "ix_messages_valid_to",
            "valid_to",
            where="valid_to IS NOT NULL",
        ),
    )

    branch_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("branches.id", ondelete="CASCADE")
    )
    role: Mapped[MessageRole] = mapped_column(enum_column(MessageRole, "message_role"))
    status: Mapped[MessageStatus] = mapped_column(enum_column(MessageStatus, "message_status"))
    content_md: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[Source | None] = mapped_column(enum_column(Source, "message_source"))
    path: Mapped[list[dict[str, Any]]] = mapped_column(Json, default=list)
    provenance: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[list[dict[str, Any]]] = mapped_column(Json, default=list)
    steward_retrieval_ids: Mapped[list[str]] = mapped_column(StrList, default=list)
    cited_entry_ids: Mapped[list[str]] = mapped_column(StrList, default=list)
    proposed_entry_ids: Mapped[list[str]] = mapped_column(StrList, default=list)
    # A web answer's knowledge expires (design §8.2); its proposed entries are then left out of
    # retrieval and deprecated, because steward's EntryCreate cannot hold valid_to yet.
    valid_to: Mapped[datetime | None] = mapped_column(UtcDateTime)
    feedback: Mapped[Feedback] = mapped_column(
        enum_column(Feedback, "message_feedback"), default=Feedback.NONE
    )
    feedback_note: Mapped[str | None] = mapped_column(Text)
    superseded_by: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("messages.id", ondelete="SET NULL")
    )


class NodeNotes(Base):
    """A node's study notes (design §10.1), the only source of the HTML export. `version` guards
    concurrent updates; `incorporated` holds watermarks of what is already merged in."""

    __tablename__ = "node_notes"

    node_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("nodes.id", ondelete="CASCADE"), unique=True
    )
    content: Mapped[dict[str, Any]] = mapped_column(Json)
    version: Mapped[int] = mapped_column(Integer)
    incorporated: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)


class Export(Base):
    """One rendered study guide (design §10.2) and the notes versions it was made from."""

    __tablename__ = "exports"

    topic_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("topics.id", ondelete="CASCADE"))
    notes_versions: Mapped[dict[str, int]] = mapped_column(Json)
    status: Mapped[ExportStatus] = mapped_column(enum_column(ExportStatus, "export_status"))
    error: Mapped[str | None] = mapped_column(Text)
    html: Mapped[str | None] = mapped_column(Text)


class UsageLog(Base):
    """One row per LLM provider attempt, failed and retried ones included (design §4, §7.2)."""

    __tablename__ = "usage_log"
    __table_args__ = (
        Index("ix_usage_log_topic_created", "topic_id", "created_at"),
        # A run's tokens are summed before each of its nodes and on every progress read.
        partial_index(
            "ix_usage_log_generation_run",
            "generation_run_id",
            where="generation_run_id IS NOT NULL",
        ),
        # A chat import's tokens are summed before each of its model calls.
        partial_index(
            "ix_usage_log_import_run", "import_run_id", where="import_run_id IS NOT NULL"
        ),
    )

    topic_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("topics.id", ondelete="SET NULL")
    )
    message_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("messages.id", ondelete="SET NULL")
    )
    generation_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "generation_runs.id", ondelete="SET NULL", name="usage_log_generation_run_id_fkey"
        ),
    )
    import_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("import_runs.id", ondelete="SET NULL", name="usage_log_import_run_id_fkey"),
    )
    role: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(200))
    attempt: Mapped[int] = mapped_column(Integer)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    path_kind: Mapped[str | None] = mapped_column(String(32))
    ok: Mapped[bool] = mapped_column(Boolean)
    error_kind: Mapped[ErrorKind | None] = mapped_column(enum_column(ErrorKind, "usage_error"))
    latency_ms: Mapped[int] = mapped_column(Integer)


class GenerationRun(Base):
    """One "generate all" (design §5.1.1): the nodes to explain, in outline order, and a budget.
    Tokens used are summed from usage_log, never stored twice."""

    __tablename__ = "generation_runs"
    __table_args__ = (
        # One unfinished run per topic (design §9: a second one is a 409).
        partial_index(
            "uq_generation_runs_one_active_per_topic",
            "topic_id",
            unique=True,
            where="status IN ('running', 'paused', 'budget_exhausted')",
        ),
        # The topic's latest run, finished or not (GET /topics/{id} latest_run_id).
        Index("ix_generation_runs_topic_created", "topic_id", "created_at"),
    )

    topic_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("topics.id", ondelete="CASCADE"))
    status: Mapped[RunStatus] = mapped_column(
        enum_column(RunStatus, "run_status"), default=RunStatus.RUNNING
    )
    node_ids: Mapped[list[uuid.UUID]] = mapped_column(UuidList)
    token_budget: Mapped[int] = mapped_column(Integer)
    estimate: Mapped[dict[str, Any]] = mapped_column(Json)


class Job(Base):
    """Outbox of writes to steward and background work (design §4). Written in B1, run from B2."""

    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_claim", "status", "run_after"),
        # Only one pending job per dedupe key (notes_update per node, design §4).
        partial_index(
            "uq_jobs_pending_dedupe",
            "dedupe_key",
            unique=True,
            where="status = 'pending' AND dedupe_key IS NOT NULL",
        ),
    )

    kind: Mapped[JobKind] = mapped_column(enum_column(JobKind, "job_kind"))
    payload: Mapped[dict[str, Any]] = mapped_column(Json, default=dict)
    idempotency_key: Mapped[str] = mapped_column(String(200), unique=True)
    status: Mapped[JobStatus] = mapped_column(
        enum_column(JobStatus, "job_status"), default=JobStatus.PENDING
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    run_after: Mapped[datetime] = mapped_column(
        UtcDateTime, server_default=func.now(), default=utcnow
    )
    last_error: Mapped[str | None] = mapped_column(Text)
    locked_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    locked_by: Mapped[str | None] = mapped_column(String(200))
    dedupe_key: Mapped[str | None] = mapped_column(String(200))


IMPORT_RUN_ACTIVE_CHECK = (
    "(active IS NULL) = (status IN ('done', 'cancelled', 'failed')) AND (active IS NULL OR active)"
)


class ImportRun(Base):
    """One upload of a Claude / ChatGPT export (design §15). One unfinished run at a time (runs
    share the conversations' watermarks): `active` is True while the run is unfinished and NULL
    after, set from `status` alone (below), and unique; NULLs are distinct on both dialects."""

    __tablename__ = "import_runs"
    __table_args__ = (
        Index("uq_import_runs_one_active", "active", unique=True),
        # The database holds the pairing too, so no write can leave an unfinished run uncounted.
        CheckConstraint(IMPORT_RUN_ACTIVE_CHECK, name="ck_import_runs_active_matches_status"),
    )

    provider: Mapped[ImportProvider] = mapped_column(enum_column(ImportProvider, "import_provider"))
    status: Mapped[ImportRunStatus] = mapped_column(
        enum_column(ImportRunStatus, "import_run_status")
    )
    # No column default: the ORM would apply it to an explicit None as well.
    active: Mapped[bool | None] = mapped_column(Boolean)
    conversation_ids: Mapped[list[uuid.UUID]] = mapped_column(UuidList)  # selected for processing
    # The upload's conversations as classified then: [{id, state, pending_turns, pending_chars}]
    items: Mapped[list[dict[str, Any]]] = mapped_column(Json)
    token_budget: Mapped[int] = mapped_column(Integer)
    estimate: Mapped[dict[str, Any]] = mapped_column(Json)
    stats: Mapped[dict[str, Any]] = mapped_column(Json)

    @validates("status")
    def _activity(self, _: str, status: ImportRunStatus) -> ImportRunStatus:
        self.active = None if status in FINISHED_IMPORT else True
        return status

    @property
    def finished(self) -> bool:
        return self.status in FINISHED_IMPORT


class ImportConversation(Base):
    """An external conversation, kept across imports so a re-upload is classified against its
    watermark (design §15): `turns_imported` turns were processed; `prefix_hash` is the hash of
    those turns, to notice an edited past. Both are advanced only by applying a run (I2)."""

    __tablename__ = "import_conversations"
    __table_args__ = (
        UniqueConstraint(
            "provider", "external_id", name="uq_import_conversations_provider_external_id"
        ),
    )

    provider: Mapped[ImportProvider] = mapped_column(enum_column(ImportProvider, "import_provider"))
    external_id: Mapped[str] = mapped_column(String(200))
    title: Mapped[str] = mapped_column(String(500))
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    last_message_at: Mapped[datetime | None] = mapped_column(UtcDateTime)
    turns: Mapped[list[dict[str, Any]]] = mapped_column(
        Json
    )  # [{role, content_md, created_at, model}]
    content_hash: Mapped[str] = mapped_column(String(64))
    prefix_hash: Mapped[str | None] = mapped_column(String(64))
    turns_imported: Mapped[int] = mapped_column(Integer, default=0)
    last_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "import_runs.id", ondelete="SET NULL", name="fk_import_conversations_last_run_id"
        ),
    )


def _run_fk() -> ForeignKey:
    return ForeignKey("import_runs.id", ondelete="CASCADE")


class ImportSegment(Base):
    """A topic segment of one conversation in one run (design §15): turns `turn_from`..`turn_to`
    (0-based, inclusive). `placement` is None until grouped, then `{"kind": "node", "node_id"}`,
    `{"kind": "draft", "key"}` (a draft node), `{"kind": "skip"}` or `{"kind": "unsorted"}`."""

    __tablename__ = "import_segments"
    __table_args__ = (
        UniqueConstraint(
            "run_id", "conversation_id", "seq", name="uq_import_segments_run_conv_seq"
        ),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, _run_fk(), index=True)
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("import_conversations.id", ondelete="CASCADE")
    )
    seq: Mapped[int] = mapped_column(Integer)
    turn_from: Mapped[int] = mapped_column(Integer)
    turn_to: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text)
    learning: Mapped[bool] = mapped_column(Boolean)
    segment_failed: Mapped[bool] = mapped_column(Boolean)  # the model's cut failed twice
    placement: Mapped[dict[str, Any] | None] = mapped_column(NullableJson)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("branches.id", ondelete="SET NULL", name="fk_import_segments_branch_id")
    )


class ImportDraft(Base):
    """A proposed new topic, under review (design §15); becomes a topic when the run is applied."""

    __tablename__ = "import_drafts"
    __table_args__ = (UniqueConstraint("run_id", "key", name="uq_import_drafts_run_key"),)

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, _run_fk())
    key: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    goal: Mapped[str] = mapped_column(Text)
    language: Mapped[Language] = mapped_column(enum_column(Language, "topic_language"))


class ImportDraftNode(Base):
    """A proposed new node (design §15): in a draft topic (`draft_topic_key`) or an existing one
    (`topic_id`); its parent a draft node (`parent_key`), an existing node (`parent_node_id`) or
    none (top level)."""

    __tablename__ = "import_draft_nodes"
    __table_args__ = (
        UniqueConstraint("run_id", "key", name="uq_import_draft_nodes_run_key"),
        CheckConstraint(
            "(draft_topic_key IS NULL) <> (topic_id IS NULL)", name="ck_import_draft_nodes_topic"
        ),
        CheckConstraint(
            "NOT (parent_key IS NOT NULL AND parent_node_id IS NOT NULL)",
            name="ck_import_draft_nodes_parent",
        ),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, _run_fk())
    key: Mapped[str] = mapped_column(String(40))
    draft_topic_key: Mapped[str | None] = mapped_column(String(40))
    topic_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("topics.id", ondelete="CASCADE", name="fk_import_draft_nodes_topic_id")
    )
    parent_key: Mapped[str | None] = mapped_column(String(40))
    parent_node_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("nodes.id", ondelete="CASCADE", name="fk_import_draft_nodes_parent_node_id"),
    )
    title: Mapped[str] = mapped_column(String(300))
    summary: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)


class ImportCard(Base):
    """A knowledge card cut from a segment (design §15, approach A): reviewed in Banyan before it
    is proposed to the knowledge base (I3)."""

    __tablename__ = "import_cards"

    segment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("import_segments.id", ondelete="CASCADE"), index=True
    )
    topic_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("topics.id", ondelete="SET NULL", name="fk_import_cards_topic_id")
    )
    node_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("nodes.id", ondelete="SET NULL", name="fk_import_cards_node_id")
    )
    title: Mapped[str] = mapped_column(String(300))
    content_md: Mapped[str] = mapped_column(Text)
    status: Mapped[ImportCardStatus] = mapped_column(
        enum_column(ImportCardStatus, "import_card_status")
    )
    edited: Mapped[bool] = mapped_column(Boolean)
    proposed_entry_id: Mapped[str | None] = mapped_column(String(200))
