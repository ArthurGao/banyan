"""ChatGPT's `conversations.json`: each conversation is a tree (`mapping`) because editing or
regenerating a message forks it. The thread the learner saw runs from `current_node` back to the
root."""

from typing import Any

from banyan.importing.chats.model import (
    BadConversation,
    ImportedConversation,
    Role,
    Turn,
    epoch,
    merge_turns,
    title_of,
)

_ROLES: dict[str, Role] = {"user": "user", "assistant": "assistant"}
# Only these carry what was said; `code`, `execution_output`, `thoughts`, browsing displays and
# `user_editable_context` (custom instructions) are tool traffic or hidden.
_SPOKEN = {"text", "multimodal_text"}


def _leaf(mapping: dict[str, Any]) -> str | None:
    """The latest leaf, for an export without a usable `current_node`."""
    leaves = [k for k, n in mapping.items() if isinstance(n, dict) and not n.get("children")]

    def when(key: str) -> float:
        message = mapping[key].get("message") or {}
        t = message.get("create_time")
        return float(t) if isinstance(t, int | float) else float("-inf")

    return max(leaves, key=when) if leaves else None


def _thread(mapping: dict[str, Any], current: object) -> list[dict[str, Any]]:
    key = current if isinstance(current, str) and current in mapping else _leaf(mapping)
    path: list[dict[str, Any]] = []
    seen: set[str] = set()
    while isinstance(key, str) and key in mapping and key not in seen:
        seen.add(key)
        node = mapping[key]
        if not isinstance(node, dict):
            break
        if isinstance(node.get("message"), dict):
            path.append(node["message"])
        key = node.get("parent")
    path.reverse()
    return path


def _part(part: object) -> str:
    if isinstance(part, str):
        return part.strip()
    if isinstance(part, dict) and part.get("content_type") == "image_asset_pointer":
        return "[image]"
    return "[attachment]"


def _turn(message: dict[str, Any]) -> Turn | None:
    author = message.get("author") or {}
    role = _ROLES.get(author.get("role", "")) if isinstance(author, dict) else None
    metadata = message.get("metadata") or {}
    content = message.get("content") or {}
    if (
        role is None
        or not isinstance(content, dict)
        or content.get("content_type") not in _SPOKEN
        or message.get("recipient", "all") != "all"
        or (isinstance(metadata, dict) and metadata.get("is_visually_hidden_from_conversation"))
    ):
        return None
    parts = [p for p in map(_part, content.get("parts") or []) if p]
    attachments = metadata.get("attachments") if isinstance(metadata, dict) else None
    for item in attachments or []:
        if isinstance(item, dict):
            parts.append(f"[attachment: {item.get('name') or 'file'}]")
    if not parts:
        return None
    model = (
        metadata.get("model_slug") if isinstance(metadata, dict) and role == "assistant" else None
    )
    return Turn(
        role,
        "\n\n".join(parts),
        epoch(message.get("create_time")),
        model if isinstance(model, str) else None,
    )


def parse_chatgpt(obj: dict[str, Any]) -> ImportedConversation:
    external_id = obj.get("id") or obj.get("conversation_id")
    if not isinstance(external_id, str) or not external_id:
        raise BadConversation("missing id")
    mapping = obj.get("mapping")
    thread = _thread(mapping, obj.get("current_node")) if isinstance(mapping, dict) else []
    turns = [t for t in map(_turn, thread) if t is not None]
    if not turns:
        raise BadConversation("no visible messages")
    return ImportedConversation(
        provider="chatgpt",
        external_id=external_id,
        title=title_of(obj.get("title")),
        created_at=epoch(obj.get("create_time")),
        updated_at=epoch(obj.get("update_time")),
        turns=merge_turns(turns),
    )
