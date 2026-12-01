"""The memory page (design §8.5): the learner's memories and KB candidate cards, managed in
steward directly. Synchronous by owner decision (2026-11-12, AGENTS.md rule 6): these change only
steward's state, and the learner expects to see the result. Each write has a fresh idempotency key:
there is no retry to replay, and a reused key would replay an earlier pin state. Steward's errors
become problems in api/errors.py (503 unreachable, its 404 / 409 as such)."""

import uuid

from banyan.errors import NotSupported, StewardNotConfigured
from banyan.steward import Memory, StewardClient, StewardRejected
from banyan.steward.client import MemoryEditor


def require(steward: StewardClient | None) -> StewardClient:
    if steward is None:
        raise StewardNotConfigured("steward is not configured (BANYAN_STEWARD_URL)")
    return steward


async def delete(steward: StewardClient, memory_id: uuid.UUID) -> None:
    try:
        await steward.delete_memory(str(memory_id), idempotency_key=key("delete"))
    except StewardRejected as exc:
        if exc.status != 409:
            raise  # 409: deleted already, which is what the learner asked for


def editor(steward: StewardClient) -> MemoryEditor:
    """Hand-written memories exist only where the backend stores memories itself (the client
    edition's knowledge folder, spec D5); steward's come from its own extraction."""
    if not isinstance(steward, MemoryEditor):
        raise NotSupported("this knowledge backend does not take memories written by hand")
    return steward


async def change(
    steward: StewardClient, memory_id: uuid.UUID, *, content: str | None, pinned: bool | None
) -> Memory:
    """Edits the text, the pin, or both; the text first, so a missing editor changes nothing."""
    changed: Memory | None = None
    if content is not None:
        changed = await editor(steward).update_memory(
            str(memory_id), content, idempotency_key=key("edit")
        )
    if pinned is not None:
        changed = await steward.set_memory_pinned(
            str(memory_id), pinned, idempotency_key=key("pin")
        )
    assert changed is not None  # the request schema requires one of the two
    return changed


def key(action: str) -> str:
    """A fresh idempotency key per write (see the module's docstring)."""
    return f"memory_page:{action}:{uuid.uuid4()}"
