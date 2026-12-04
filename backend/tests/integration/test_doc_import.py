"""Importing a document as a topic (design §5.6, doc-import spec §6, §8): preview writes nothing,
import builds the tree in one transaction, each section's text is its node's explanation."""

import hashlib
from pathlib import Path
from typing import Any

import httpx

from banyan.llm import Role
from banyan.llm.fakes import FakeLLM
from banyan.models import (
    Branch,
    Job,
    JobKind,
    Message,
    Node,
    Source,
    Topic,
    UsageLog,
    enqueue,
)
from tests.conftest import (
    API_TOKEN,
    NOT_FRESH,
    Sessions,
    client_for,
    create_branch,
    rows,
    worker_ctx,
)
from tests.integration.test_notes import notes_json, run_notes_job
from tests.integration.test_projects_api import create_project

FIXTURE = Path(__file__).parents[1] / "fixtures" / "import" / "handbook_sample.html"
HANDBOOK = FIXTURE.read_bytes()
FIRST = "它是什么，解决什么问题"  # noqa: RUF001


def upload(data: bytes = HANDBOOK, name: str = FIXTURE.name) -> dict[str, Any]:
    return {"file": (name, data, "application/octet-stream")}


async def do_import(api: httpx.AsyncClient, **form: str) -> dict[str, Any]:
    response = await api.post("/v1/imports/document", files=upload(), data=form)
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_preview_writes_nothing(api: httpx.AsyncClient, db: Sessions) -> None:
    response = await api.post("/v1/imports/document/preview", files=upload())
    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["title"] == "llm-steward 学习手册"
    assert preview["format"] == "html"
    assert preview["languages_found"] == ["zh", "en"]
    assert preview["language"] == "zh"
    assert [n["title"] for n in preview["nodes"]] == [
        FIRST,
        "总体架构：治理层 + adapter",
    ]
    second = preview["nodes"][1]
    assert [c["title"] for c in second["children"]] == ["三条架构规则", "三种部署组合"]
    arch_text = (
        "一个 FastAPI 服务，分四层。\n\n```mermaid\nflowchart TB\n  A[Callers] --> B[Access]\n```"  # noqa: RUF001
    )
    assert second["chars"] == len(arch_text)
    assert {(w["kind"], w["count"]) for w in preview["warnings"]} == {("image", 1), ("mermaid", 1)}
    assert await rows(db, Topic) == []

    english = await api.post(
        "/v1/imports/document/preview", files=upload(), data={"language": "en"}
    )
    assert english.json()["title"] == "llm-steward Field Guide"


async def test_import_builds_topic(api: httpx.AsyncClient, db: Sessions) -> None:
    detail = await do_import(api)
    topic = detail["topic"]
    assert topic["title"] == "llm-steward 学习手册"
    assert (topic["outline_status"], topic["explain_mode"], topic["language"]) == (
        "confirmed",
        "manual",
        "zh",
    )
    assert topic["goal"].startswith("一个 AI 记忆与知识的治理层")

    nodes = sorted(await rows(db, Node), key=lambda n: (n.depth, n.position))
    by_title = {n.title: n for n in nodes}
    assert [(n.title, n.depth, n.position) for n in nodes] == [
        (FIRST, 0, 0),
        ("总体架构：治理层 + adapter", 0, 1),
        ("三条架构规则", 1, 0),
        ("三种部署组合", 1, 1),
    ]
    arch = by_title["总体架构：治理层 + adapter"]
    assert by_title["三条架构规则"].parent_id == arch.id
    assert {n.origin.value for n in nodes} == {"outline"}
    assert {n.status.value for n in nodes} == {"not_started"}

    messages = await rows(db, Message)
    branches = await rows(db, Branch)
    assert len(messages) == len(branches) == 4  # every section of the fixture has text
    for m in messages:
        assert m.source == Source.IMPORTED
        assert m.provenance == "import:html:handbook_sample.html"
        assert m.citations == []
        assert m.path == [
            {
                "step": "import",
                "status": "ok",
                "detail": {
                    "file": "handbook_sample.html",
                    "format": "html",
                    "sha256": hashlib.sha256(HANDBOOK).hexdigest(),
                    "language": "zh",
                },
            }
        ]
    node_page = (await api.get(f"/v1/nodes/{arch.id}")).json()
    assert node_page["explanation"]["source"] == "imported"
    body = node_page["explanation"]["content_md"]
    assert "一个 FastAPI 服务，分四层。" in body  # noqa: RUF001


async def test_section_without_text_gets_no_explanation(
    api: httpx.AsyncClient, db: Sessions
) -> None:
    doc = b"# T\n\n## Parent\n\n### Child\n\nchild text\n"
    response = await api.post("/v1/imports/document", files=upload(doc, "t.md"))
    assert response.status_code == 201, response.text
    assert [b.title for b in await rows(db, Branch)] == ["Child"]
    assert len(await rows(db, Message)) == 1


async def test_import_enqueues_only_collection_ensure(api: httpx.AsyncClient, db: Sessions) -> None:
    await do_import(api)
    assert [j.kind for j in await rows(db, Job)] == [JobKind.COLLECTION_ENSURE]
    assert await rows(db, UsageLog) == []


async def test_import_title_and_project(api: httpx.AsyncClient, db: Sessions) -> None:
    project = await create_project(api)
    detail = await do_import(api, title="X", project_id=project["id"], language="en")
    assert detail["topic"]["title"] == "X"
    assert detail["topic"]["project_id"] == project["id"]
    assert detail["topic"]["language"] == "en"

    missing = await api.post(
        "/v1/imports/document",
        files=upload(),
        data={"project_id": "0190a6f0-0000-7000-8000-000000000000"},
    )
    assert missing.status_code == 422, missing.text
    assert len(await rows(db, Topic)) == 1  # nothing of the refused import was written


async def test_rejections_are_422(api: httpx.AsyncClient, migrated_url: str, db: Sessions) -> None:
    pdf = await api.post("/v1/imports/document", files=upload(b"%PDF", "a.pdf"))
    assert pdf.status_code == 422 and ".pdf" in pdf.text
    flat = await api.post("/v1/imports/document/preview", files=upload(b"just text\n", "a.md"))
    assert flat.status_code == 422 and "headings" in flat.text
    async with client_for(
        migrated_url, token=API_TOKEN, settings={"import_max_bytes": 10}
    ) as small:
        big = await small.post("/v1/imports/document", files=upload())
    assert big.status_code == 422 and "larger than 10 bytes" in big.text
    assert await rows(db, Topic) == []


async def test_feedback_on_imported_is_422(api: httpx.AsyncClient, db: Sessions) -> None:
    await do_import(api)
    message = (await rows(db, Message))[0]
    response = await api.post(f"/v1/messages/{message.id}/feedback", json={"feedback": "good"})
    assert response.status_code == 422, response.text
    reanswer = await api.post(
        f"/v1/messages/{message.id}/feedback", json={"feedback": "wrong", "reanswer": True}
    )
    assert reanswer.status_code == 422, reanswer.text
    after = next(m for m in await rows(db, Message) if m.id == message.id)
    assert after.feedback.value == "none"
    assert JobKind.NOTES_UPDATE not in [j.kind for j in await rows(db, Job)]


async def test_ask_on_imported_node_sees_explanation(
    api: httpx.AsyncClient, fake_llm: FakeLLM, db: Sessions
) -> None:
    text = "".join(f"Sentence number {i:04d} about governance. " for i in range(120))
    assert len(text) > 4000
    doc = f"# Guide\n\n## Governance\n\n{text}\n".encode()
    response = await api.post("/v1/imports/document", files=upload(doc, "g.md"))
    assert response.status_code == 201, response.text
    node = (await rows(db, Node))[0]

    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH)
    fake_llm.script(Role.ANSWER_COMPOSE, "It decides what may be remembered.")
    branch_id = await create_branch(api, str(node.id))
    asked = await api.post(f"/v1/branches/{branch_id}/ask", json={"question": "What is it?"})
    assert asked.status_code == 200, asked.text
    prompt = fake_llm.calls_of(Role.ANSWER_COMPOSE)[-1].prompt
    assert text.strip()[:3000] in prompt
    assert text.strip()[:3001] not in prompt


async def test_import_twice_makes_two_topics(api: httpx.AsyncClient, db: Sessions) -> None:
    first = await do_import(api)
    second = await do_import(api)
    assert first["topic"]["id"] != second["topic"]["id"]
    assert len(await rows(db, Topic)) == 2
    assert len(await rows(db, Node)) == 8


async def test_notes_label_imported_explanation(
    api: httpx.AsyncClient, db: Sessions, migrated_url: str
) -> None:
    await do_import(api)
    node = next(n for n in await rows(db, Node) if n.title == "三条架构规则")
    async with db() as s:
        await enqueue(
            s, JobKind.NOTES_UPDATE, key="notes_update:test", payload={"node_id": str(node.id)},
            dedupe_key=f"notes:{node.id}",
        )  # fmt: skip
        await s.commit()
    writer = FakeLLM({Role.NOTES_UPDATE: [notes_json(key_points=["Only effective knowledge"])]})
    assert await run_notes_job(worker_ctx(db, migrated_url, writer)) == "done"
    (call,) = writer.calls_of(Role.NOTES_UPDATE)
    assert "只把生效的知识同步出去。" in call.prompt
    assert 'kind="imported"' in call.prompt
    assert 'kind="kb"' not in call.prompt


async def test_imported_sections_are_not_counted_as_answers(api: httpx.AsyncClient) -> None:
    topic_id = (await do_import(api))["topic"]["id"]
    (usage,) = (await api.get(f"/v1/usage?topic_id={topic_id}")).json()
    assert (usage["answers"], usage["kb_answers"]) == (0, 0)
    export = (await api.post(f"/v1/topics/{topic_id}/export")).json()
    page = (await api.get(f"/v1/exports/{export['id']}")).text
    assert "Answers by source" not in page
