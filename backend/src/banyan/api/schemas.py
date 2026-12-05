"""Request and response bodies of `/v1` (the frontend's contract, design §9)."""

import uuid
from datetime import datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from banyan.models import (
    BranchKind,
    ExplainMode,
    ExportStatus,
    Feedback,
    ImportProvider,
    ImportRunStatus,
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
from banyan.pipeline.events import PathEntry
from banyan.services.llm_choice import Cli
from banyan.services.notes import NotesContent


class _Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class TopicCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    goal: str | None = Field(default=None, max_length=2000)
    level: Level = Level.BEGINNER
    language: Language = Language.EN  # owner 2026-12-01
    instructions: str | None = Field(default=None, max_length=10_000)
    project_id: uuid.UUID | None = Field(default=None, description="The project it goes in, if any")


class TopicPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    goal: str | None = Field(default=None, max_length=2000)
    level: Level | None = None
    language: Language | None = None
    instructions: str | None = Field(default=None, max_length=10_000)
    status: TopicStatus | None = None
    explain_mode: ExplainMode | None = Field(
        default=None, description="Can change at any time after confirming (design §5.1 step 5)"
    )
    project_id: uuid.UUID | None = Field(
        default=None, description="Moves the topic into this project; null takes it out of one"
    )


class TopicOut(_Out):
    id: uuid.UUID
    title: str
    project_id: uuid.UUID | None
    goal: str | None
    level: Level
    language: Language
    instructions: str | None
    status: TopicStatus
    outline_status: OutlineStatus
    explain_mode: ExplainMode
    created_at: datetime


class ProjectIn(BaseModel):
    """A new project, or a project's new name."""

    title: str = Field(min_length=1, max_length=200)


class ProjectOut(_Out):
    """A group of topics (design §4); the topics name their project (`TopicOut.project_id`)."""

    id: uuid.UUID
    title: str
    created_at: datetime


class TopicSummary(TopicOut):
    nodes: int
    done: int


class NodeOut(_Out):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    position: int
    depth: int
    title: str
    summary: str | None
    status: NodeStatus
    origin: NodeOrigin


class TopicDetail(BaseModel):
    topic: TopicOut
    nodes: list[NodeOut] = Field(
        description="The outline, flat: parent_id and position give the tree"
    )
    latest_run_id: uuid.UUID | None = Field(
        default=None, description="The topic's most recent generation run, finished or not"
    )
    branches: list["BranchOut"] = Field(
        default_factory=list,
        description="The question branches under the topic's nodes, oldest first",
    )
    max_levels: int = Field(
        description="How many levels the outline may have (BANYAN_OUTLINE_MAX_LEVELS, 3 or 4)"
    )


class ConfirmOutline(BaseModel):
    explain_mode: ExplainMode = ExplainMode.MANUAL


class NodeCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    summary: str | None = Field(default=None, max_length=2000)
    parent_id: uuid.UUID | None = None
    position: int | None = Field(default=None, ge=0, description="Default: last among siblings")
    origin: NodeOrigin = NodeOrigin.USER


class NodePatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    summary: str | None = Field(default=None, max_length=2000)
    status: NodeStatus | None = None


class NodeMove(BaseModel):
    parent_id: uuid.UUID | None
    position: int = Field(ge=0)


class TopicDeleted(BaseModel):
    proposed_entry_ids: list[str] = Field(
        description="KB entries proposed by the topic's answers; kept in steward unless deprecated"
    )


class NodeDeleted(BaseModel):
    proposed_entry_ids: list[str] = Field(
        description="KB entries proposed by this node's answers; kept in steward unless deprecated"
    )


class BranchCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)


class BranchPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    node_id: uuid.UUID | None = Field(default=None, description="Move the branch to another node")
    closed: bool | None = None


class ImportedBranchRef(BaseModel):
    branch_id: uuid.UUID
    node_id: uuid.UUID
    topic_id: uuid.UUID
    title: str


class ImportOriginOut(BaseModel):
    """Where an imported branch came from (design §15)."""

    provider: ImportProvider
    conversation_title: str
    started_at: datetime | None
    others: list[ImportedBranchRef] = Field(description="Other branches cut from the same chat")


class BranchOut(_Out):
    id: uuid.UUID
    node_id: uuid.UUID
    kind: BranchKind
    title: str
    closed_at: datetime | None
    created_at: datetime


class MessageOut(_Out):
    id: uuid.UUID
    branch_id: uuid.UUID
    role: MessageRole
    status: MessageStatus
    content_md: str
    source: Source | None
    path: list[PathEntry]
    provenance: str | None
    citations: list[dict[str, Any]]
    feedback: Feedback
    superseded_by: uuid.UUID | None
    created_at: datetime


class NodeDetail(BaseModel):
    node: NodeOut
    explanation: MessageOut | None
    explanation_status: Literal["none", "generating", "done", "failed"] = Field(
        description="generating: a background job or another stream is making it (design §5.1.1)"
    )
    branches: list[BranchOut]


class BranchDetail(BaseModel):
    branch: BranchOut
    messages: list[MessageOut] = Field(description="Committed messages only (status done)")
    import_origin: ImportOriginOut | None = Field(
        default=None, description="An imported branch's chat (design §15)"
    )


class AskBody(BaseModel):
    question: str = Field(min_length=1, max_length=4000)
    allow_web: bool = Field(
        default=True,
        description="False: no web tools (B4); a time-sensitive answer gets warnings=[stale_risk]",
    )


class EstimateOut(BaseModel):
    nodes: int = Field(description="Nodes still without an explanation")
    tokens_per_node: int
    total: int
    basis: Literal["history", "default"] = Field(
        description="history: median of the last 50 explanations; default: configured guess"
    )


class RunCreate(BaseModel):
    token_budget: int | None = Field(
        default=None, gt=0, description="Default: BANYAN_BULK_MAX_TOKENS"
    )


class RunPatch(BaseModel):
    action: Literal["pause", "resume", "cancel"] | None = None
    add_budget: int | None = Field(default=None, gt=0)


class RunNode(BaseModel):
    node_id: uuid.UUID
    status: Literal["none", "generating", "done", "failed"]


class RunOut(BaseModel):
    id: uuid.UUID
    topic_id: uuid.UUID
    status: RunStatus
    token_budget: int
    tokens_used: int
    estimate: EstimateOut
    nodes: list[RunNode] = Field(description="In outline order")
    created_at: datetime


class NotesOut(BaseModel):
    node_id: uuid.UUID
    version: int = Field(description="0: no notes yet")
    content: NotesContent | None
    updated_at: datetime | None


class ExportOut(_Out):
    id: uuid.UUID
    topic_id: uuid.UUID
    status: ExportStatus
    error: str | None
    notes_versions: dict[str, int] = Field(description="node id -> notes version used")
    created_at: datetime


class FeedbackIn(BaseModel):
    feedback: Literal["good", "wrong", "incomplete"]
    note: str | None = Field(default=None, max_length=2000)
    reanswer: bool = Field(
        default=True, description="wrong/incomplete: stream a new answer (SSE) instead of JSON"
    )


class TopicUsageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    topic_id: uuid.UUID
    title: str
    answers: int
    kb_answers: int
    hit_rate: float = Field(description="Share of committed answers that came from the KB")
    tokens_by_role: dict[str, int]
    estimated_tokens_saved: int = Field(
        description="KB answers times this topic's average strong-model answer (design §11.2)"
    )


class MemoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    content: str
    memory_type: str
    pinned: bool = Field(description="Always apply: put in every answer's context (design §8.5)")
    created_at: datetime
    updated_at: datetime


class MemoryPageOut(BaseModel):
    items: list[MemoryOut]
    next_cursor: str | None


MemoryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class MemoryCreate(BaseModel):
    content: MemoryText
    pinned: bool = False


class MemoryPatch(BaseModel):
    """`pinned`: always apply this memory. `content`: new text (where the backend takes memories
    written by hand; 404 `not_supported` otherwise). At least one of the two."""

    pinned: bool | None = None
    content: MemoryText | None = None

    @model_validator(mode="after")
    def _something(self) -> Self:
        if self.pinned is None and self.content is None:
            raise ValueError("give pinned, content or both")
        return self


class CandidateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    title: str
    content: str
    reason: str | None
    risk_level: Literal["low", "medium", "high"]
    created_at: datetime
    expires_at: datetime | None


class CandidatePageOut(BaseModel):
    items: list[CandidateOut]
    next_cursor: str | None


class CandidateDecision(BaseModel):
    decision: Literal["accept", "reject"] = Field(
        description="accept: the card becomes a knowledge base entry"
    )
    note: str | None = Field(default=None, max_length=2000)


class ClassifyIn(BaseModel):
    question: str = Field(min_length=1, max_length=4000)


class NewNodeIn(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(default="", max_length=2000)
    parent_id: uuid.UUID | None = None
    position: int = Field(default=0, ge=0)


class ClassifyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    node_id: uuid.UUID | None = Field(description="The node the question belongs to, if any")
    confidence: float
    confident: bool = Field(description="False: ask the learner (offer suggested_node)")
    suggested_node: NewNodeIn | None = Field(
        description="When not confident: a node the outline lacks, to add if the learner agrees"
    )


class QuickAskIn(AskBody):
    node_id: uuid.UUID | None = Field(default=None, description="Ask in this node")
    new_node: NewNodeIn | None = Field(
        default=None, description="Or add this node (origin=question) and ask there"
    )

    @model_validator(mode="after")
    def _one_place(self) -> Self:
        if (self.node_id is None) == (self.new_node is None):
            raise ValueError("give exactly one of node_id and new_node")
        return self


class MetaOut(BaseModel):
    edition: Literal["server", "client"]
    memory_editing: bool = Field(description="Memories can be written and edited by hand")
    web_search: bool = Field(description="A search provider is configured")
    llm_choice: bool = Field(description="The AI that answers can be chosen in Settings")
    chat_import_enabled: bool = Field(description="Claude / ChatGPT exports can be imported")


class CliOptionOut(BaseModel):
    id: Cli
    label: str
    strong_model: str = Field(description="Writes outlines, explanations and answers")
    cheap_model: str = Field(description="Judges, notes and drafts")
    ready: bool = Field(description="Installed and signed in to the subscription")
    problems: list[str] = Field(description="Why it is not ready, as the CLI's checks say")
    warning: str | None = Field(
        description="Shown before choosing it (Gemini: Antigravity's terms)"
    )


class LlmChoiceOut(BaseModel):
    chosen: Cli
    gemini_warning_accepted: bool
    options: list[CliOptionOut]


class LlmChoiceIn(BaseModel):
    cli: Cli
    accept_gemini_warning: bool = Field(
        default=False,
        description="The learner accepted Antigravity's risk (needed once for Gemini)",
    )


class PreviewNode(BaseModel):
    title: str
    chars: int = Field(description="Length of the section's own text; 0: made when opened")
    children: list["PreviewNode"]


class PreviewWarning(BaseModel):
    kind: Literal["deep_heading", "image", "mermaid"]
    count: int


class DocumentPreview(BaseModel):
    """What an imported document would become (design §5.6); nothing is written."""

    title: str
    goal: str | None
    format: Literal["html", "md"]
    language: Literal["zh", "en"]
    languages_found: list[Literal["zh", "en"]] = Field(
        description="Both when the document is bilingual: the learner picks one"
    )
    nodes: list[PreviewNode]
    warnings: list[PreviewWarning]


# --- Chat import (design §15) ---------------------------------------------------------------------


class ImportEstimate(BaseModel):
    tokens: int
    basis: Literal["chars"] = Field(description="Estimated from the pending text's length")
    grouping: int = Field(default=0, description="Of `tokens`, grouping's share (by batch)")


class UnparseableOut(BaseModel):
    title: str
    reason: str


class ImportStats(BaseModel):
    total: int = Field(description="Conversations read from the upload")
    new: int
    continued: int = Field(description="Have turns past the watermark")
    edited: int = Field(description="Turns before the watermark changed")
    unchanged: int
    unparseable: list[UnparseableOut]


class ImportConversationOut(BaseModel):
    id: uuid.UUID
    title: str
    last_message_at: datetime | None
    state: Literal["new", "continued", "edited", "unchanged"]
    pending_turns: int = Field(description="Turns not processed yet; 0 = nothing to select")
    pending_chars: int
    selected: bool


class ImportProgressOut(BaseModel):
    conversations: int
    segmented: int = Field(description="Conversations cut into segments")
    failed: int = Field(description="Conversations whose segmenting gave up")
    batches: int = Field(description="Grouping batches, 0 until grouping starts")
    grouped: int


class ImportRunOut(_Out):
    id: uuid.UUID
    provider: ImportProvider
    status: ImportRunStatus
    finished: bool = Field(description="Done, cancelled or failed: another import may start")
    created_at: datetime
    token_budget: int
    estimate: ImportEstimate
    stats: ImportStats
    conversation_ids: list[uuid.UUID] = Field(description="Selected for processing")
    conversations: list[ImportConversationOut] | None = Field(
        default=None, description="The upload's conversations; absent in the list of runs"
    )
    tokens_used: int | None = Field(default=None, description="Absent in the list of runs")
    progress: ImportProgressOut | None = Field(default=None, description="Absent in the list")


class ImportSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    conversation_ids: list[uuid.UUID]


class ImportStart(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["start"]
    token_budget: int | None = Field(default=None, gt=0)


class ImportControl(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["pause", "resume", "cancel"] | None = None
    add_budget: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _something(self) -> Self:
        if self.action is None and self.add_budget is None:
            raise ValueError("give an action or add_budget")
        return self


ImportRunPatch = ImportSelection | ImportStart | ImportControl


DRAFT_KEY = r"^[a-z0-9-]{1,40}$"
DraftKey = Annotated[str, StringConstraints(pattern=DRAFT_KEY)]


class ReviewNodeOut(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    depth: int
    position: int
    title: str


class ReviewTopicOut(BaseModel):
    id: uuid.UUID
    title: str
    nodes: list[ReviewNodeOut]


class ImportDraftOut(BaseModel):
    key: str
    title: str
    goal: str
    language: Language


class ImportDraftNodeOut(BaseModel):
    key: str
    draft_topic_key: str | None
    topic_id: uuid.UUID | None
    parent_key: str | None
    parent_node_id: uuid.UUID | None
    title: str
    summary: str
    position: int
    depth: int


class OnNode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["node"]
    node_id: uuid.UUID


class OnDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["draft"]
    key: DraftKey


class Skipped(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["skip", "unsorted"]


ImportPlacement = Annotated[OnNode | OnDraft | Skipped, Field(discriminator="kind")]


class ImportSegmentOut(BaseModel):
    id: uuid.UUID
    conversation_id: uuid.UUID
    conversation_title: str
    seq: int
    title: str
    summary: str
    learning: bool
    segment_failed: bool
    placement: ImportPlacement | None = Field(description="None until grouped")
    turns: tuple[int, int] = Field(description="First and last turn, 0-based, inclusive")
    card_count: int


class FailedConversationOut(BaseModel):
    id: uuid.UUID
    title: str


class ImportReviewOut(BaseModel):
    topics: list[ReviewTopicOut] = Field(description="Every existing topic, for the picker")
    drafts: list[ImportDraftOut]
    draft_nodes: list[ImportDraftNodeOut]
    segments: list[ImportSegmentOut]
    failed_conversations: list[FailedConversationOut]
    retrying: list[FailedConversationOut] = Field(
        description="Retried conversations being segmented again; Build waits for them"
    )
    stale: int = Field(description="Segments the last apply sent back to unsorted: target deleted")
    apply_failed: bool = Field(description="The last apply gave up; nothing of it was built")


class ImportTurnOut(BaseModel):
    role: str
    content_md: str
    created_at: datetime | None


class ImportSegmentTextOut(BaseModel):
    id: uuid.UUID
    title: str
    turns: list[ImportTurnOut]


class ImportApply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: uuid.UUID | None = Field(default=None, description="The project new topics go in")


class ImportDraftIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=300)
    goal: str = Field(default="", max_length=2000)
    language: Language


class ImportDraftNodeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=300)
    summary: str = Field(default="", max_length=2000)
    draft_topic_key: DraftKey | None = None
    topic_id: uuid.UUID | None = None
    parent_key: DraftKey | None = None
    parent_node_id: uuid.UUID | None = None
    position: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def _one_topic_one_parent(self) -> Self:
        if (self.draft_topic_key is None) == (self.topic_id is None):
            raise ValueError("give draft_topic_key or topic_id, not both")
        if self.parent_key is not None and self.parent_node_id is not None:
            raise ValueError("give parent_key or parent_node_id, not both")
        return self
