"""Enumerations of design §4. Values are what the database and the API carry."""

from enum import StrEnum


class Level(StrEnum):
    BEGINNER = "beginner"
    INTERMEDIATE = "intermediate"
    ADVANCED = "advanced"


class Language(StrEnum):
    ZH = "zh"
    EN = "en"
    MIXED = "mixed"

    @property
    def prompt_name(self) -> str:
        """How prompts name the language the learner wants answers in."""
        return {
            Language.ZH: "Chinese",
            Language.EN: "English",
            Language.MIXED: "the learner's mix of Chinese and English",
        }[self]


class TopicStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"


class OutlineStatus(StrEnum):
    DRAFT = "draft"
    CONFIRMED = "confirmed"


class ExplainMode(StrEnum):
    ALL = "all"
    PREFETCH = "prefetch"
    MANUAL = "manual"


class NodeStatus(StrEnum):
    NOT_STARTED = "not_started"
    LEARNING = "learning"
    DONE = "done"


class NodeOrigin(StrEnum):
    OUTLINE = "outline"
    USER = "user"
    PREREQUISITE = "prerequisite"
    QUESTION = "question"
    IMPORT = "import"  # made by applying a chat import (design §15)


class BranchKind(StrEnum):
    MAIN = "main"
    QUESTION = "question"
    IMPORTED = "imported"  # a segment of an imported conversation (design §15)


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class MessageStatus(StrEnum):
    STREAMING = "streaming"
    DONE = "done"
    ABORTED = "aborted"
    FAILED = "failed"


class Source(StrEnum):
    KB = "kb"
    LLM = "llm"
    WEB = "web"
    MIXED = "mixed"
    IMPORTED = "imported"  # an explanation taken from an imported document (design §5.6)


# What answered a question: an imported section is the learner's own text, not an answer, so it is
# not counted, rated or re-answered (design §5.6).
ANSWER_SOURCES = (Source.KB, Source.LLM, Source.WEB, Source.MIXED)


class Feedback(StrEnum):
    NONE = "none"
    GOOD = "good"
    WRONG = "wrong"
    INCOMPLETE = "incomplete"


class ErrorKind(StrEnum):
    TIMEOUT = "timeout"
    PROVIDER = "provider"
    VALIDATION = "validation"
    BUDGET = "budget"
    ABORTED = "aborted"  # the client went away mid-stream (design §9)


class JobKind(StrEnum):
    NODE_EXPLAIN = "node_explain"
    COLLECTION_ENSURE = "collection_ensure"
    KB_PROPOSE = "kb_propose"
    KB_FEEDBACK = "kb_feedback"
    KB_DEPRECATE = "kb_deprecate"
    NOTES_UPDATE = "notes_update"
    EPISODE_SUBMIT = "episode_submit"
    EXPORT_RENDER = "export_render"
    BRANCH_COMPRESS = "branch_compress"
    IMPORT_SEGMENT = "import_segment"
    IMPORT_GROUP = "import_group"
    IMPORT_APPLY = "import_apply"


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"
    DEAD = "dead"


class RunStatus(StrEnum):
    RUNNING = "running"
    PAUSED = "paused"
    BUDGET_EXHAUSTED = "budget_exhausted"
    CANCELLED = "cancelled"
    DONE = "done"


ACTIVE_RUN = (RunStatus.RUNNING, RunStatus.PAUSED, RunStatus.BUDGET_EXHAUSTED)


class ExportStatus(StrEnum):
    PENDING = "pending"
    DONE = "done"
    FAILED = "failed"


class ImportProvider(StrEnum):
    """Where an imported conversation came from (design §15)."""

    CLAUDE = "claude"
    CHATGPT = "chatgpt"


class ImportRunStatus(StrEnum):
    """A chat import run (design §15). All of them now, so later stages need no CHECK change."""

    PARSED = "parsed"
    SEGMENTING = "segmenting"
    GROUPING = "grouping"
    REVIEW = "review"
    APPLYING = "applying"
    DONE = "done"
    CANCELLED = "cancelled"
    PAUSED = "paused"
    BUDGET_EXHAUSTED = "budget_exhausted"
    FAILED = "failed"


FINISHED_IMPORT = (ImportRunStatus.DONE, ImportRunStatus.CANCELLED, ImportRunStatus.FAILED)


class ImportCardStatus(StrEnum):
    """A knowledge card from a chat import (design §15): `draft` until its segment is imported,
    then `pending` until the learner decides (I3)."""

    DRAFT = "draft"
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    PROPOSED = "proposed"
    FAILED = "failed"
