"""Builders of synthetic Claude.ai and ChatGPT exports (design §15). Synthetic only: never copy a
real export."""

import json
import zipfile
from pathlib import Path
from typing import Any


def _node(
    nid: str, parent: str | None, children: list[str], message: dict[str, Any] | None
) -> dict[str, Any]:
    return {"id": nid, "parent": parent, "children": children, "message": message}


def chatgpt_message(
    mid: str,
    role: str,
    parts: list[Any],
    *,
    t: float | None = 1735689600.0,
    model: str | None = None,
    content_type: str = "text",
    recipient: str = "all",
    hidden: bool = False,
) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    if model:
        metadata["model_slug"] = model
    if hidden:
        metadata["is_visually_hidden_from_conversation"] = True
    return {
        "id": mid,
        "author": {"role": role, "name": None, "metadata": {}},
        "create_time": t,
        "content": {"content_type": content_type, "parts": parts},
        "status": "finished_successfully",
        "metadata": metadata,
        "recipient": recipient,
    }


def chatgpt_conversation(**over: Any) -> dict[str, Any]:
    """Four visible turns; the second user turn has two assistant answers (a regeneration), and
    `current_node` points at the second one."""
    mapping = {
        "root": _node("root", None, ["sys"], None),
        "sys": _node("sys", "root", ["u1"], chatgpt_message("sys", "system", [""], t=None)),
        "u1": _node("u1", "sys", ["a1"], chatgpt_message("u1", "user", ["Q1"], t=1735689600.0)),
        "a1": _node(
            "a1",
            "u1",
            ["u2"],
            chatgpt_message("a1", "assistant", ["A1"], t=1735689601.0, model="gpt-4o"),
        ),
        "u2": _node(
            "u2", "a1", ["a2a", "a2b"], chatgpt_message("u2", "user", ["Q2"], t=1735689602.0)
        ),
        "a2a": _node(
            "a2a",
            "u2",
            [],
            chatgpt_message("a2a", "assistant", ["A2"], t=1735689603.0, model="gpt-4o"),
        ),
        "a2b": _node(
            "a2b",
            "u2",
            [],
            chatgpt_message(
                "a2b", "assistant", ["A2 (regenerated)"], t=1735689604.0, model="gpt-4o"
            ),
        ),
    }
    conv: dict[str, Any] = {
        "id": "c-1",
        "conversation_id": "c-1",
        "title": "Threads",
        "create_time": 1735689600.0,
        "update_time": 1735689604.0,
        "mapping": mapping,
        "current_node": "a2b",
    }
    conv.update(over)
    return conv


def chatgpt_linear(
    cid: str, turns: list[tuple[str, str]], *, title: str = "Chat", t0: float = 1735689600.0
) -> dict[str, Any]:
    """A conversation without branches: `turns` are (role, text) in order."""
    mapping: dict[str, Any] = {"root": _node("root", None, [], None)}
    parent = "root"
    for i, (role, text) in enumerate(turns):
        nid = f"{cid}-m{i}"
        mapping[parent]["children"].append(nid)
        mapping[nid] = _node(nid, parent, [], chatgpt_message(nid, role, [text], t=t0 + i))
        parent = nid
    return {
        "id": cid,
        "title": title,
        "create_time": t0,
        "update_time": t0 + len(turns),
        "mapping": mapping,
        "current_node": parent,
    }


def claude_conversation(**over: Any) -> dict[str, Any]:
    conv: dict[str, Any] = {
        "uuid": "k-1",
        "name": "Ownership",
        "created_at": "2025-01-01T00:00:00.000000Z",
        "updated_at": "2025-01-01T00:05:00.000000Z",
        "chat_messages": [
            {
                "uuid": "m1",
                "sender": "human",
                "text": "hi",
                "content": [{"type": "text", "text": "hi"}],
                "created_at": "2025-01-01T00:00:00.000000Z",
                "attachments": [],
                "files": [],
            },
            {
                "uuid": "m2",
                "sender": "assistant",
                "text": "hello",
                "content": [{"type": "text", "text": "hello"}],
                "created_at": "2025-01-01T00:00:05.000000Z",
                "attachments": [],
                "files": [],
            },
        ],
    }
    conv.update(over)
    return conv


def export_zip(
    tmp_path: Path,
    conversations: list[dict[str, Any]],
    *,
    name: str = "conversations.json",
    extra: dict[str, bytes] | None = None,
    zip_name: str = "export.zip",
) -> Path:
    path = tmp_path / zip_name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(name, json.dumps(conversations))
        for member, data in (extra or {}).items():
            z.writestr(member, data)
    return path
