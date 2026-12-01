"""Knowledge-base-first answering on the local Markdown knowledge base (client edition, §14),
through Banyan's API and worker, models faked. Runs on PostgreSQL and SQLite alike.

1. A question the KB cannot answer goes to compose; the answer is proposed back and becomes a
   Markdown file in the topic's folder.
2. The same thing asked in other Chinese words is answered from the KB, citing that file.
3. "Wrong" on that KB answer reaches the entry as unhelpful feedback.
"""

import json
import uuid
from pathlib import Path
from typing import Any

import httpx

from banyan.knowledge import LocalKnowledge, files
from banyan.llm import Role
from banyan.llm.fakes import FakeLLM
from banyan.main import create_app
from banyan.models import JobKind, Message
from banyan.steward import collection_name
from tests.conftest import (
    API_TOKEN,
    Sessions,
    app_client,
    create_node,
    create_topic,
    run_next,
    settings_for,
    sse_events,
    worker_ctx,
)

QUESTION = "Kubernetes Service 给一组 pod 提供了什么？"
AGAIN = "Service 为 pod 提供什么样的稳定地址"
ANSWER = "Service 给一组 pod 一个稳定的虚拟 IP 和 DNS 名, 并在它们之间做负载均衡。"
DRAFT = json.dumps({"title": "Kubernetes Service 给 pod 的稳定地址", "content": ANSWER,
                    "risk_level": "low"})  # fmt: skip
HIT = json.dumps({"sufficient": True, "coverage": 0.9, "missing": []})


async def test_kb_first_round_trip_on_local_markdown(
    db: Sessions, migrated_url: str, tmp_path: Path
) -> None:
    knowledge = LocalKnowledge(tmp_path / "kb")
    llm = FakeLLM(
        {
            Role.ANSWER_COMPOSE: [ANSWER, "重新回答: " + ANSWER],
            Role.KB_DRAFT_ENTRY: [DRAFT],
            Role.JUDGE_SUFFICIENCY: [HIT],
            Role.ANSWER_FROM_KB: ["它给 pod 一个稳定的虚拟 IP 和 DNS 名 [S1]。"],
        },
        roles=[
            Role.ANSWER_COMPOSE, Role.KB_DRAFT_ENTRY, Role.JUDGE_SUFFICIENCY,
            Role.ANSWER_FROM_KB, Role.NOTES_UPDATE,
        ],
    )  # fmt: skip
    app = create_app(settings_for(migrated_url), steward=knowledge, llm=llm.client())
    worker = worker_ctx(db, migrated_url, llm, knowledge)
    async with app_client(app, token=API_TOKEN) as api:
        topic = await create_topic(api, title="Kubernetes 网络")
        node = await create_node(api, topic["id"], "Services")
        assert await run_next(worker, [JobKind.COLLECTION_ENSURE.value]) == "done"
        folder = knowledge.root / collection_name(topic["id"])
        assert folder.is_dir()

        # 1. Nothing known yet: compose answers, and the answer becomes a Markdown file.
        first = await _ask(api, node["id"], "Q1", QUESTION)
        assert first["source"] == "llm"
        assert await run_next(worker, [JobKind.KB_PROPOSE.value]) == "done"
        (entry_id,) = await _proposed(db, first["message_id"])
        doc = files.parse((folder / f"{entry_id}.md").read_text(encoding="utf-8"))
        assert doc.meta["title"] == "Kubernetes Service 给 pod 的稳定地址"
        assert {"author:ai", f"node:{node['id']}"} <= set(doc.meta["tags"])

        # 2. Asked in other words: answered from the KB, citing that file.
        second = await _ask(api, node["id"], "Q2", AGAIN)
        assert second["source"] == "kb"
        assert {p["step"]: p["status"] for p in second["path"]}["judge"] == "hit"
        async with db() as s:
            answer = await s.get(Message, uuid.UUID(second["message_id"]))
            assert answer is not None and answer.cited_entry_ids == [entry_id]

        # 3. "Wrong" on the KB answer: the entry gets unhelpful feedback.
        wrong = await api.post(
            f"/v1/messages/{second['message_id']}/feedback", json={"feedback": "wrong"}
        )
        assert wrong.status_code == 200, wrong.text
        assert await run_next(worker, [JobKind.KB_FEEDBACK.value]) == "done"
        assert await knowledge.feedback_counts(entry_id) == (0, 1)
    await knowledge.aclose()


async def _ask(api: httpx.AsyncClient, node_id: str, title: str, question: str) -> dict[str, Any]:
    branch = (await api.post(f"/v1/nodes/{node_id}/branches", json={"title": title})).json()
    events = sse_events(
        (await api.post(f"/v1/branches/{branch['id']}/ask", json={"question": question})).text
    )
    assert events[-1][0] == "done", events[-1]
    done: dict[str, Any] = events[-1][1]
    return done


async def _proposed(db: Sessions, message_id: object) -> list[str]:
    async with db() as s:
        message = await s.get(Message, uuid.UUID(str(message_id)))
        assert message is not None
        return list(message.proposed_entry_ids)
