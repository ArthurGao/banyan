"""Chat import, stage I1 (design §15, §9): upload an export, classify its conversations against
their watermark, narrow the selection or cancel."""

import asyncio
import json
import math
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from sqlalchemy import Uuid, bindparam, select, text
from sqlalchemy.exc import IntegrityError

from banyan.importing.chats import Turn, turns_hash
from banyan.models import ImportConversation, ImportProvider, ImportRun, ImportRunStatus
from banyan.models.types import UuidList
from banyan.services import chat_imports
from tests.conftest import API_TOKEN, Sessions, client_for, rows
from tests.unit.chat_import_samples import chatgpt_conversation, chatgpt_linear, export_zip


def _run(status: ImportRunStatus) -> ImportRun:
    return ImportRun(
        provider=ImportProvider.CHATGPT,
        status=status,
        conversation_ids=[],
        items=[],
        token_budget=1000,
        estimate={},
        stats={},
    )


async def test_one_active_run_is_enforced_by_the_database(db: Sessions) -> None:
    finished = [ImportRunStatus.CANCELLED, ImportRunStatus.DONE, ImportRunStatus.FAILED]
    async with db() as s, s.begin():
        s.add_all([*map(_run, finished), _run(ImportRunStatus.PARSED)])
    assert [r.active for r in await rows(db, ImportRun)] == [None, None, None, True]
    with pytest.raises(IntegrityError):
        async with db() as s, s.begin():
            s.add(_run(ImportRunStatus.REVIEW))


@pytest.mark.parametrize(
    ("status", "active"),
    [("parsed", None), ("review", False), ("done", True), ("cancelled", False)],
)
async def test_active_must_match_the_status_even_in_raw_sql(
    db: Sessions, status: str, active: bool | None
) -> None:
    # Bypassing the ORM: an unfinished run with active NULL would slip past the unique index.
    insert = text(
        "INSERT INTO import_runs (id, provider, status, active, conversation_ids, items,"
        " token_budget, estimate, stats, created_at, updated_at) VALUES (:id, 'chatgpt',"
        " :status, :active, :ids, '[]', 1, '{}', '{}', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
    ).bindparams(bindparam("ids", type_=UuidList), bindparam("id", type_=Uuid))
    with pytest.raises(IntegrityError):
        async with db() as s, s.begin():
            await s.execute(
                insert, {"id": uuid.uuid4(), "status": status, "active": active, "ids": []}
            )


async def test_finishing_a_run_frees_the_slot(db: Sessions) -> None:
    async with db() as s, s.begin():
        run = _run(ImportRunStatus.PARSED)
        s.add(run)
    async with db() as s, s.begin():
        (await s.get_one(ImportRun, run.id)).status = ImportRunStatus.DONE
        s.add(_run(ImportRunStatus.PARSED))
    assert sorted(r.active is True for r in await rows(db, ImportRun)) == [False, True]


# --- the API (I1) -------------------------------------------------------------------------------

ENABLED = {"chat_import_enabled": True}


@pytest.fixture
async def chats(migrated_url: str) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(migrated_url, token=API_TOKEN, settings=ENABLED) as client:
        yield client


async def upload(api: httpx.AsyncClient, path: Path, *, status: int = 201) -> dict[str, Any]:
    kind = "application/zip" if path.suffix == ".zip" else "application/json"
    data = await asyncio.to_thread(path.read_bytes)
    response = await api.post("/v1/imports/chats", content=data, headers={"Content-Type": kind})
    assert response.status_code == status, response.text
    body: dict[str, Any] = response.json()
    return body


def turns_of(texts: list[str]) -> list[tuple[str, str]]:
    return [("user" if i % 2 == 0 else "assistant", t) for i, t in enumerate(texts)]


def segmenting(chars: int, conversations: int) -> int:
    return math.ceil(chars / 3.5 * 1.15) + 1500 * conversations


def grouping(segments: int, batches: int) -> int:
    return math.ceil((batches * 8000 + segments * 300) / 3.5 * 1.15) + 2000 * batches


def estimate(chars: int, conversations: int) -> int:
    """Segmenting plus grouping (I2): a few conversations, one batch of 3 segments each."""
    return segmenting(chars, conversations) + grouping(3 * conversations, 1)


async def test_upload_parses_and_counts(chats: httpx.AsyncClient, tmp_path: Path) -> None:
    a = chatgpt_linear("A", turns_of(["q1", "a1", "q2", "a2"]), title="Alpha", t0=1735689600.0)
    b = chatgpt_linear("B", turns_of(["question", "answer"]), title="Beta", t0=1735776000.0)
    broken = chatgpt_conversation(id="X", conversation_id="X", title="Broken", mapping={})
    run = await upload(chats, export_zip(tmp_path, [a, b, broken]))
    assert run["provider"] == "chatgpt"
    assert run["status"] == "parsed"
    assert run["stats"] == {
        "total": 2,
        "new": 2,
        "continued": 0,
        "edited": 0,
        "unchanged": 0,
        "unparseable": [{"title": "Broken", "reason": "no visible messages"}],
    }
    convs = run["conversations"]
    assert [c["title"] for c in convs] == ["Beta", "Alpha"]  # latest message first
    assert [(c["state"], c["pending_turns"], c["pending_chars"], c["selected"]) for c in convs] == [
        ("new", 2, 14, True),
        ("new", 4, 8, True),
    ]
    assert run["estimate"] == {
        "tokens": estimate(22, 2),
        "basis": "chars",
        "grouping": grouping(6, 1),
    }
    assert run["token_budget"] == 500_000
    got = (await chats.get(f"/v1/imports/chats/{run['id']}")).json()
    assert got["conversations"] == convs
    listed = (await chats.get("/v1/imports/chats")).json()
    assert [(r["id"], r["conversations"]) for r in listed] == [(run["id"], None)]


async def test_reupload_classifies_against_the_watermark(
    chats: httpx.AsyncClient, db: Sessions, tmp_path: Path
) -> None:
    a4 = turns_of(["qa1", "aa1", "qa2", "aa2"])
    b2 = turns_of(["qb1", "ab1"])
    c2 = turns_of(["qc1", "ac1"])
    first = await upload(
        chats,
        export_zip(tmp_path, [chatgpt_linear(k, t) for k, t in (("A", a4), ("B", b2), ("C", c2))]),
    )
    assert (
        await chats.patch(f"/v1/imports/chats/{first['id']}", json={"action": "cancel"})
    ).status_code == 200
    async with db() as s, s.begin():
        for conv in await s.scalars(select(ImportConversation)):
            done = {"A": a4, "B": b2, "C": c2}[conv.external_id]
            conv.turns_imported = len(done)
            conv.prefix_hash = turns_hash([Turn(r, c, None) for r, c in done])  # type: ignore[arg-type]

    a6 = [*a4, *turns_of(["qa3", "aa3"])]
    b3 = [*turns_of(["qb1 edited", "ab1"]), ("user", "qb2")]
    again = await upload(
        chats,
        export_zip(tmp_path, [chatgpt_linear(k, t) for k, t in (("A", a6), ("B", b3), ("C", c2))]),
    )
    states = sorted((c["state"], c["pending_turns"], c["selected"]) for c in again["conversations"])
    assert states == [("continued", 2, True), ("edited", 1, True), ("unchanged", 0, False)]
    assert again["stats"]["continued"] == 1
    assert again["stats"]["edited"] == 1
    assert again["stats"]["unchanged"] == 1
    assert again["stats"]["new"] == 0
    unchanged = next(c for c in again["conversations"] if c["state"] == "unchanged")
    assert unchanged["id"] not in again["conversation_ids"]
    assert len(again["conversation_ids"]) == 2
    assert again["estimate"]["tokens"] == estimate(len("qa3aa3") + len("qb2"), 2)


async def test_same_conversation_is_stored_once(
    chats: httpx.AsyncClient, db: Sessions, tmp_path: Path
) -> None:
    first = await upload(chats, export_zip(tmp_path, [chatgpt_linear("A", turns_of(["q", "a"]))]))
    await chats.patch(f"/v1/imports/chats/{first['id']}", json={"action": "cancel"})
    await upload(
        chats,
        export_zip(tmp_path, [chatgpt_linear("A", turns_of(["q", "a", "q2"]), title="Renamed")]),
    )
    (row,) = await rows(db, ImportConversation)
    assert row.title == "Renamed"
    assert [t["content_md"] for t in row.turns] == ["q", "a", "q2"]
    assert row.turns[0]["created_at"] == "2025-01-01T00:00:00+00:00"
    assert row.turns_imported == 0


async def test_second_upload_while_one_is_active_is_409(
    chats: httpx.AsyncClient, tmp_path: Path
) -> None:
    path = export_zip(tmp_path, [chatgpt_linear("A", turns_of(["q", "a"]))])
    first = await upload(chats, path)
    refused = await chats.post(
        "/v1/imports/chats", content=path.read_bytes(), headers={"Content-Type": "application/zip"}
    )
    assert refused.status_code == 409
    assert refused.json()["title"] == "import_active"
    assert first["id"] in refused.json()["detail"]
    cancelled = await chats.patch(f"/v1/imports/chats/{first['id']}", json={"action": "cancel"})
    assert cancelled.json()["status"] == "cancelled"
    await upload(chats, path)


async def test_narrowing_the_selection(chats: httpx.AsyncClient, tmp_path: Path) -> None:
    run = await upload(
        chats,
        export_zip(
            tmp_path,
            [chatgpt_linear("A", turns_of(["aaaa"])), chatgpt_linear("B", turns_of(["bb"]))],
        ),
    )
    a = next(c["id"] for c in run["conversations"] if c["pending_chars"] == 4)
    narrowed = await chats.patch(f"/v1/imports/chats/{run['id']}", json={"conversation_ids": [a]})
    assert narrowed.status_code == 200, narrowed.text
    body = narrowed.json()
    assert body["conversation_ids"] == [a]
    assert body["estimate"]["tokens"] == estimate(4, 1)
    assert [c["selected"] for c in body["conversations"] if c["id"] == a] == [True]
    assert sum(c["selected"] for c in body["conversations"]) == 1

    stranger = await chats.patch(
        f"/v1/imports/chats/{run['id']}", json={"conversation_ids": [str(uuid.uuid4())]}
    )
    assert stranger.status_code == 422
    await chats.patch(f"/v1/imports/chats/{run['id']}", json={"action": "cancel"})
    late = await chats.patch(f"/v1/imports/chats/{run['id']}", json={"conversation_ids": [a]})
    assert late.status_code == 409
    again = await chats.patch(f"/v1/imports/chats/{run['id']}", json={"action": "cancel"})
    assert again.status_code == 409


async def test_not_an_export_and_too_large(migrated_url: str, tmp_path: Path) -> None:
    junk = export_zip(tmp_path, [chatgpt_linear("A", turns_of(["q"]))], name="users.json")
    conv = chatgpt_linear("A", turns_of(["x" * 5000]))
    big = export_zip(tmp_path, [conv], zip_name="big.zip")  # compresses to well under 1000 bytes
    big_json = tmp_path / "conversations.json"
    big_json.write_text(json.dumps([conv]))
    async with client_for(migrated_url, token=API_TOKEN, settings=ENABLED) as api:
        refused = await upload(api, junk, status=422)
        assert refused["title"] == "unsupported_export"
    small = {**ENABLED, "chat_import_max_upload_bytes": 1000}
    async with client_for(migrated_url, token=API_TOKEN, settings=small) as api:
        assert (await upload(api, big_json, status=413))["title"] == "too_large"
        assert (await upload(api, big, status=201))["status"] == "parsed"
    unpacked = {**ENABLED, "chat_import_max_bytes": 1000}
    async with client_for(migrated_url, token=API_TOKEN, settings=unpacked) as api:
        assert (await upload(api, big, status=413))["title"] == "too_large"
        # Refused before anything was stored: still only the run of the accepted upload above.
        assert len((await api.get("/v1/imports/chats")).json()) == 1


async def test_import_disabled_is_404_and_meta_says_so(migrated_url: str, tmp_path: Path) -> None:
    async with client_for(migrated_url, token=API_TOKEN) as api:
        assert (await api.get("/v1/imports/chats")).status_code == 404
        path = export_zip(tmp_path, [chatgpt_linear("A", turns_of(["q"]))])
        await upload(api, path, status=404)
        assert (await api.get("/v1/meta")).json()["chat_import_enabled"] is False
    async with client_for(migrated_url, token=API_TOKEN, settings=ENABLED) as api:
        assert (await api.get("/v1/meta")).json()["chat_import_enabled"] is True


async def test_unknown_run_is_404(chats: httpx.AsyncClient) -> None:
    assert (await chats.get(f"/v1/imports/chats/{uuid.uuid4()}")).status_code == 404


async def test_a_chunked_upload_is_cut_off_at_the_limit(migrated_url: str) -> None:
    async def body() -> AsyncIterator[
        bytes
    ]:  # no Content-Length: only the running count can stop it
        for _ in range(100):
            yield b"x" * 1000

    small = {**ENABLED, "chat_import_max_upload_bytes": 5000}
    async with client_for(migrated_url, token=API_TOKEN, settings=small) as api:
        response = await api.post(
            "/v1/imports/chats", content=body(), headers={"Content-Type": "application/json"}
        )
    assert response.status_code == 413
    assert response.json()["title"] == "too_large"


def test_the_estimate_counts_grouping_by_batch() -> None:
    """Chat-import spec §5.4: grouping is estimated by batch, so a budget set at the estimate does
    not stop at the first group batch. 3 segments a conversation are assumed until segmenting."""

    def items(n: int) -> list[dict[str, Any]]:
        return [{"id": str(uuid.UUID(int=i + 1)), "pending_chars": 70} for i in range(n)]

    for n, batches in ((1, 1), (60, 2)):  # 180 segments at 150 a batch: two batches
        picked = items(n)
        got = chat_imports._estimate(picked, {uuid.UUID(i["id"]) for i in picked}, group_batch=150)
        assert got == {
            "tokens": segmenting(70 * n, n) + grouping(3 * n, batches),
            "basis": "chars",
            "grouping": grouping(3 * n, batches),
        }
