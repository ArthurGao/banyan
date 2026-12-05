"""Claude.ai's `conversations.json`: an array of
`{uuid, name, created_at, updated_at, chat_messages[]}`. The export names no model, so `Turn.model`
is None (provenance says `unknown`)."""

from typing import Any

from banyan.importing.chats.model import (
    BadConversation,
    ImportedConversation,
    Role,
    Turn,
    iso,
    merge_turns,
    title_of,
)

_ROLES: dict[str, Role] = {"human": "user", "assistant": "assistant"}


def _text(message: dict[str, Any]) -> str:
    blocks = message.get("content")
    texts: list[str] = []
    if isinstance(blocks, list):
        texts = [
            b["text"]
            for b in blocks
            if isinstance(b, dict) and b.get("type") == "text" and isinstance(b.get("text"), str)
        ]
    if not texts and isinstance(message.get("text"), str):
        texts = [message["text"]]
    parts = [t.strip() for t in texts if t.strip()]
    for key in ("attachments", "files"):
        for item in message.get(key) or []:
            if isinstance(item, dict):
                parts.append(f"[attachment: {item.get('file_name') or 'file'}]")
    return "\n\n".join(parts)


def parse_claude(obj: dict[str, Any]) -> ImportedConversation:
    external_id = obj.get("uuid")
    if not isinstance(external_id, str) or not external_id:
        raise BadConversation("missing id")
    turns: list[Turn] = []
    for message in obj.get("chat_messages") or []:
        if not isinstance(message, dict) or (role := _ROLES.get(message.get("sender", ""))) is None:
            continue
        if content := _text(message):
            turns.append(Turn(role, content, iso(message.get("created_at"))))
    if not turns:
        raise BadConversation("no visible messages")
    return ImportedConversation(
        provider="claude",
        external_id=external_id,
        title=title_of(obj.get("name")),
        created_at=iso(obj.get("created_at")),
        updated_at=iso(obj.get("updated_at")),
        turns=merge_turns(turns),
    )
