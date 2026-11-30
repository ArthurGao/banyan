"""What a streaming operation (outline, explain, ask) reports while it runs (design §9).

The API turns these into SSE events (api/sse.py, the only place the wire format is defined); a
worker (B2) ignores the tokens.
"""

import uuid
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field

from banyan.llm import RoleError, Unavailable
from banyan.models import Node, Source

if TYPE_CHECKING:
    from banyan.pipeline.types import Citation


class PathEntry(BaseModel):
    """One step of a message's `path` (design §6.2): stored on it and sent as SSE `path`."""

    step: str
    status: str
    detail: dict[str, Any] = Field(default_factory=dict)


@dataclass(frozen=True)
class PathEvent:
    entry: PathEntry


@dataclass(frozen=True)
class TokenEvent:
    text: str


@dataclass(frozen=True)
class ToolEvent:
    """The answer loop called a tool (design §9). Tokens sent before it were the model thinking
    aloud: the answer is the tokens after the last one."""

    name: str
    query: str | None = None
    url: str | None = None


@dataclass(frozen=True)
class CitationEvent:
    """One source the answer cites (design §9), sent once the answer is complete."""

    citation: "Citation"


@dataclass(frozen=True)
class OutlineEvent:
    nodes: list[Node]


@dataclass(frozen=True)
class DoneEvent:
    message_id: uuid.UUID | None
    source: Source | None
    input_tokens: int
    output_tokens: int
    path: list[PathEntry] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ErrorEvent:
    code: str
    message: str
    # Why the model was out of reach (design §7.1), for a background job to pause on; never sent.
    unavailable: Unavailable | None = None

    @classmethod
    def from_role(cls, exc: RoleError) -> "ErrorEvent":
        return cls(exc.code, str(exc), exc.unavailable)


Event = PathEvent | TokenEvent | ToolEvent | CitationEvent | OutlineEvent | DoneEvent | ErrorEvent
