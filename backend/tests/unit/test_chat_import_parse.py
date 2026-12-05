"""Claude.ai and ChatGPT exports parsed into one shape (design §15; chat-import spec §5.1)."""

import json
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

from banyan.importing.chats import ExportError, Turn, read_export, turns_hash
from tests.unit.chat_import_samples import (
    chatgpt_conversation,
    chatgpt_linear,
    chatgpt_message,
    claude_conversation,
    export_zip,
)

MAX = 10_000_000


def _json(tmp_path: Path, data: Any, name: str = "conversations.json") -> Path:
    path = tmp_path / name
    path.write_text(json.dumps(data))
    return path


def test_chatgpt_follows_current_node_not_the_regenerated_branch(tmp_path: Path) -> None:
    conv = chatgpt_conversation()
    conv["mapping"]["a2a"]["message"]["create_time"] = (
        1735689609.0  # the abandoned answer is the latest leaf
    )
    parsed = read_export(export_zip(tmp_path, [conv]), max_bytes=MAX)
    assert parsed.provider == "chatgpt"
    (got,) = parsed.conversations
    assert got.external_id == "c-1"
    assert got.title == "Threads"
    assert [t.content_md for t in got.turns] == ["Q1", "A1", "Q2", "A2 (regenerated)"]
    assert [t.role for t in got.turns] == ["user", "assistant", "user", "assistant"]
    assert got.turns[3].model == "gpt-4o"
    assert got.turns[0].model is None


def test_chatgpt_skips_system_tool_and_hidden_messages_and_merges_consecutive_assistant_parts(
    tmp_path: Path,
) -> None:
    conv = chatgpt_linear("c-2", [("user", "Q")])
    nodes = [
        chatgpt_message("ctx", "user", ["custom instructions"], hidden=True),
        chatgpt_message("call", "assistant", ["print(1)"], content_type="code", recipient="python"),
        chatgpt_message("out", "tool", ["1"], content_type="execution_output"),
        chatgpt_message("img", "assistant", ['{"prompt": "a cat"}'], recipient="dalle.text2im"),
        chatgpt_message("a1", "assistant", ["part one"]),
        chatgpt_message("a2", "assistant", ["part two"]),
        chatgpt_message("think", "assistant", ["hmm"], content_type="thoughts"),
    ]
    parent = conv["current_node"]
    for m in nodes:
        conv["mapping"][parent]["children"].append(m["id"])
        conv["mapping"][m["id"]] = {"id": m["id"], "parent": parent, "children": [], "message": m}
        parent = m["id"]
    conv["current_node"] = parent
    (parsed,) = read_export(_json(tmp_path, [conv]), max_bytes=MAX).conversations
    assert [(t.role, t.content_md) for t in parsed.turns] == [
        ("user", "Q"),
        ("assistant", "part one\n\npart two"),
    ]


def test_chatgpt_image_and_attachment_parts_become_placeholders(tmp_path: Path) -> None:
    conv = chatgpt_linear("c-3", [("user", "x"), ("assistant", "ok")])
    first = conv["mapping"]["c-3-m0"]["message"]
    first["content"] = {
        "content_type": "multimodal_text",
        "parts": [
            "look",
            {"content_type": "image_asset_pointer", "asset_pointer": "file-service://x"},
        ],
    }
    first["metadata"]["attachments"] = [{"name": "a.pdf"}]
    (parsed,) = read_export(_json(tmp_path, [conv]), max_bytes=MAX).conversations
    assert parsed.turns[0].content_md == "look\n\n[image]\n\n[attachment: a.pdf]"


def test_chatgpt_without_current_node_takes_the_latest_leaf(tmp_path: Path) -> None:
    for current in (None, "nowhere"):
        conv = chatgpt_conversation(current_node=current)
        conv["mapping"]["a2a"]["message"]["create_time"] = 1735689609.0  # now the latest leaf
        (parsed,) = read_export(_json(tmp_path, [conv]), max_bytes=MAX).conversations
        assert parsed.turns[-1].content_md == "A2"


def test_chatgpt_parent_cycle_does_not_hang(tmp_path: Path) -> None:
    conv = chatgpt_conversation()
    conv["mapping"]["root"]["parent"] = "a2b"  # a corrupt export
    (parsed,) = read_export(_json(tmp_path, [conv]), max_bytes=MAX).conversations
    assert [t.content_md for t in parsed.turns] == ["Q1", "A1", "Q2", "A2 (regenerated)"]


def test_claude_prefers_text_blocks_and_notes_attachments(tmp_path: Path) -> None:
    conv = claude_conversation()
    conv["chat_messages"][0].update(
        text="ignored when content has text",
        content=[
            {"type": "text", "text": "hi"},
            {"type": "thinking", "thinking": "secret"},
            {"type": "tool_use", "name": "web_search", "input": {}},
            {"type": "tool_result", "content": []},
        ],
        attachments=[{"file_name": "a.pdf", "extracted_content": "PDF TEXT"}],
        files=[{"file_name": "b.png"}],
    )
    conv["chat_messages"][1].pop("content")  # older exports: only `text`
    parsed = read_export(_json(tmp_path, [conv]), max_bytes=MAX)
    assert parsed.provider == "claude"
    (c,) = parsed.conversations
    assert (c.external_id, c.title) == ("k-1", "Ownership")
    assert [(t.role, t.content_md) for t in c.turns] == [
        ("user", "hi\n\n[attachment: a.pdf]\n\n[attachment: b.png]"),
        ("assistant", "hello"),
    ]
    assert all(t.model is None for t in c.turns)


def test_times_are_aware_utc(tmp_path: Path) -> None:
    g = chatgpt_conversation(create_time=1735689600.5, update_time=None)
    k = claude_conversation()
    (gc,) = read_export(_json(tmp_path, [g], "g.json"), max_bytes=MAX).conversations
    (kc,) = read_export(_json(tmp_path, [k], "k.json"), max_bytes=MAX).conversations
    assert gc.created_at == datetime(2025, 1, 1, 0, 0, 0, 500000, tzinfo=UTC)
    assert gc.updated_at is None
    assert kc.created_at == datetime(2025, 1, 1, tzinfo=UTC)
    assert kc.turns[1].created_at == datetime(2025, 1, 1, 0, 0, 5, tzinfo=UTC)
    assert kc.created_at is not None and kc.created_at.tzinfo is not None


def test_a_broken_conversation_is_listed_not_fatal(tmp_path: Path) -> None:
    good = chatgpt_conversation()
    empty_mapping = chatgpt_conversation(
        id="c-empty", conversation_id="c-empty", title="Empty", mapping={}
    )
    only_system = chatgpt_linear("c-sys", [("system", "x")], title="Sys")
    no_id = chatgpt_conversation(title="No id")
    del no_id["id"], no_id["conversation_id"]
    not_a_dict = "garbage"
    parsed = read_export(
        _json(tmp_path, [good, empty_mapping, only_system, no_id, not_a_dict]), max_bytes=MAX
    )
    assert [c.external_id for c in parsed.conversations] == ["c-1"]
    assert [(u.title, u.reason) for u in parsed.unparseable] == [
        ("Empty", "no visible messages"),
        ("Sys", "no visible messages"),
        ("No id", "missing id"),
        ("Untitled", "not a conversation"),
    ]


def test_empty_title_becomes_untitled(tmp_path: Path) -> None:
    (c,) = read_export(_json(tmp_path, [claude_conversation(name="")]), max_bytes=MAX).conversations
    assert c.title == "Untitled"


def test_reads_split_files_and_ignores_images(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "split.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(
            "export/conversations-001.json", json.dumps([chatgpt_linear("c-b", [("user", "b")])])
        )
        z.writestr(
            "export/conversations-000.json", json.dumps([chatgpt_linear("c-a", [("user", "a")])])
        )
        z.writestr("export/file-x.png", b"\0" * 5_000_000)
        z.writestr("export/chat.html", "<html></html>")
        z.writestr("export/my-conversations.json", "not read")
    opened: list[str] = []
    real_open = zipfile.ZipFile.open

    def spy(self: zipfile.ZipFile, name: Any, *a: Any, **kw: Any) -> Any:
        opened.append(name if isinstance(name, str) else name.filename)
        return real_open(self, name, *a, **kw)

    monkeypatch.setattr(zipfile.ZipFile, "open", spy)
    parsed = read_export(path, max_bytes=MAX)
    assert [c.external_id for c in parsed.conversations] == ["c-a", "c-b"]
    assert opened == ["export/conversations-000.json", "export/conversations-001.json"]


def test_a_bare_conversations_json_is_accepted(tmp_path: Path) -> None:
    parsed = read_export(_json(tmp_path, [claude_conversation()]), max_bytes=MAX)
    assert [c.external_id for c in parsed.conversations] == ["k-1"]


@pytest.mark.parametrize(
    ("builder", "code"),
    [
        (
            lambda p: export_zip(p, [chatgpt_conversation()], name="users.json"),
            "unsupported_export",
        ),
        (lambda p: _json(p, {"conversations": []}), "unsupported_export"),
        (lambda p: _json(p, []), "unsupported_export"),
        (lambda p: _json(p, [{"foo": 1}]), "unsupported_export"),
        (
            lambda p: (p / "x.json").write_bytes(b"\xff{not json") and p / "x.json",
            "unsupported_export",
        ),
        (lambda p: _json(p, [claude_conversation(), chatgpt_conversation()]), "mixed_export"),
    ],
)
def test_not_an_export_is_rejected(tmp_path: Path, builder: Any, code: str) -> None:
    with pytest.raises(ExportError) as e:
        read_export(builder(tmp_path), max_bytes=MAX)
    assert e.value.code == code


def test_too_large_counts_bytes_read_not_the_header(tmp_path: Path) -> None:
    conv = chatgpt_linear("c-big", [("user", "x" * 2000)])
    with pytest.raises(ExportError) as e:
        read_export(export_zip(tmp_path, [conv]), max_bytes=1000)
    assert e.value.code == "too_large"
    with pytest.raises(ExportError) as e:
        read_export(_json(tmp_path, [conv]), max_bytes=1000)
    assert e.value.code == "too_large"


def test_too_large_holds_when_the_zip_header_lies(tmp_path: Path) -> None:
    path = export_zip(tmp_path, [chatgpt_linear("c-big", [("user", "x" * 5000)])])
    data = bytearray(path.read_bytes())
    # Rewrite every recorded uncompressed size (local header and central directory) to 10 bytes.
    with zipfile.ZipFile(path) as z:
        info = z.infolist()[0]
    size = info.file_size.to_bytes(4, "little")
    assert data.count(size) >= 2
    data = data.replace(size, (10).to_bytes(4, "little"))
    path.write_bytes(bytes(data))
    with pytest.raises(ExportError) as e:
        read_export(path, max_bytes=1000)
    assert e.value.code in {"too_large", "unsupported_export"}


def test_hash_ignores_times_and_models() -> None:
    a = [
        Turn("user", "q", datetime(2025, 1, 1, tzinfo=UTC)),
        Turn("assistant", "a", None, "gpt-4o"),
    ]
    b = [Turn("user", "q", None), Turn("assistant", "a", datetime(2026, 1, 1, tzinfo=UTC), "o3")]
    c = [Turn("user", "q", None), Turn("assistant", "b", None)]
    assert turns_hash(a) == turns_hash(b)
    assert turns_hash(a) != turns_hash(c)
    assert turns_hash([]) != turns_hash(a)
    assert len(turns_hash(a)) == 64


@pytest.mark.parametrize(
    ("broken", "imported"),
    [
        ({"attachments": 7}, False),  # not a list: the conversation cannot be read
        ({"files": "x.png"}, True),  # a string of non-files: ignored
        ({"content": [{"type": "text", "text": None}], "text": 5}, True),  # no text: turn skipped
        ({"created_at": ["not", "a", "time"]}, True),  # no time
    ],
)
def test_a_malformed_claude_field_lists_that_conversation_only(
    tmp_path: Path, broken: dict[str, Any], imported: bool
) -> None:
    bad = claude_conversation(uuid="k-bad", name="Bad")
    bad["chat_messages"][0].update(broken)
    parsed = read_export(_json(tmp_path, [claude_conversation(), bad]), max_bytes=MAX)
    assert [c.external_id for c in parsed.conversations] == (
        ["k-1", "k-bad"] if imported else ["k-1"]
    )
    expected = [] if imported else [("k-bad", "Bad", "malformed conversation")]
    assert [(u.external_id, u.title, u.reason) for u in parsed.unparseable] == expected


def test_a_malformed_chatgpt_field_lists_that_conversation_only(tmp_path: Path) -> None:
    bad = chatgpt_linear("c-bad", [("user", "q")], title="Bad")
    bad["mapping"]["c-bad-m0"]["message"]["metadata"] = {"attachments": 3}
    parsed = read_export(_json(tmp_path, [chatgpt_conversation(), bad]), max_bytes=MAX)
    assert [c.external_id for c in parsed.conversations] == ["c-1"]
    assert [(u.external_id, u.reason) for u in parsed.unparseable] == [
        ("c-bad", "malformed conversation")
    ]


def test_any_conversations_json_variant_is_read(tmp_path: Path) -> None:
    path = tmp_path / "v.zip"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(
            "conversations_part-a.json", json.dumps([chatgpt_linear("c-a", [("user", "a")])])
        )
    assert [c.external_id for c in read_export(path, max_bytes=MAX).conversations] == ["c-a"]
