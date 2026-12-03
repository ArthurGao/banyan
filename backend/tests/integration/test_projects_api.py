"""Projects group topics (design §4, §9); deleting one leaves its topics ungrouped."""

import uuid
from typing import Any, cast

import httpx

from banyan.llm import Role
from banyan.llm.fakes import FakeLLM
from banyan.steward import FakeSteward, collection_name
from tests.conftest import (
    API_TOKEN,
    NOT_FRESH,
    client_for,
    create_branch,
    create_topic,
    explained_node,
)


async def create_project(api: httpx.AsyncClient, title: str = "Databases") -> dict[str, Any]:
    response = await api.post("/v1/projects", json={"title": title})
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def test_projects_are_created_listed_and_renamed(
    api: httpx.AsyncClient,
) -> None:
    await create_project(api, "Databases")
    lang = await create_project(api, "Languages")
    listed = (await api.get("/v1/projects")).json()
    assert [p["title"] for p in listed] == ["Databases", "Languages"]

    renamed = await api.patch(f"/v1/projects/{lang['id']}", json={"title": "Rust"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["title"] == "Rust"
    assert [p["title"] for p in (await api.get("/v1/projects")).json()] == ["Databases", "Rust"]


async def test_a_topic_carries_its_project_and_moves_in_and_out(api: httpx.AsyncClient) -> None:
    db = await create_project(api)
    topic = await create_topic(api)
    assert topic["project_id"] is None

    moved = await api.patch(f"/v1/topics/{topic['id']}", json={"project_id": db["id"]})
    assert moved.json()["project_id"] == db["id"]
    listed = {t["id"]: t["project_id"] for t in (await api.get("/v1/topics")).json()}
    assert listed[topic["id"]] == db["id"]

    out = await api.patch(f"/v1/topics/{topic['id']}", json={"project_id": None})
    assert out.json()["project_id"] is None


async def test_deleting_a_project_keeps_its_topics_ungrouped(api: httpx.AsyncClient) -> None:
    db = await create_project(api)
    topic = await create_topic(api, project_id=db["id"])

    deleted = await api.delete(f"/v1/projects/{db['id']}")
    assert deleted.status_code == 204, deleted.text

    assert (await api.get("/v1/projects")).json() == []
    kept = (await api.get(f"/v1/topics/{topic['id']}")).json()["topic"]
    assert kept["project_id"] is None


async def test_an_unknown_project_is_refused(api: httpx.AsyncClient) -> None:
    missing = str(uuid.uuid4())
    created = await api.post("/v1/topics", json={"title": "T", "project_id": missing})
    assert created.status_code == 422, created.text
    topic = await create_topic(api)
    moved = await api.patch(f"/v1/topics/{topic['id']}", json={"project_id": missing})
    assert moved.status_code == 422, moved.text
    assert (await api.patch(f"/v1/projects/{missing}", json={"title": "x"})).status_code == 404
    assert (await api.delete(f"/v1/projects/{missing}")).status_code == 404


async def test_an_answer_in_a_project_searches_the_project_scope(
    migrated_url: str, fake_llm: FakeLLM
) -> None:
    steward = FakeSteward()
    async with client_for(migrated_url, fake_llm, token=API_TOKEN, steward=steward) as api:
        db = await create_project(api)
        sibling = await create_topic(api, title="Indexes", project_id=db["id"])
        outside = await create_topic(api, title="Rust")
        topic_id, _, _ = await explained_node(api, fake_llm, "Services route traffic.")
        await api.patch(f"/v1/topics/{topic_id}", json={"project_id": db["id"]})
        steward.retrievals.clear()
        fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH)
        fake_llm.script(Role.ANSWER_COMPOSE, "Again.")
        node_id = (await api.get(f"/v1/topics/{topic_id}")).json()["nodes"][0]["id"]
        branch_id = await create_branch(api, node_id)
        asked = await api.post(f"/v1/branches/{branch_id}/ask", json={"question": "Why?"})
        assert asked.status_code == 200, asked.text

    mine, theirs, far = (collection_name(t) for t in (topic_id, sibling["id"], outside["id"]))
    scopes = [sorted(cast(list[str], r["collections"])) for r in steward.retrievals]
    assert scopes[2:] == [sorted([mine, theirs, "inbox"]), sorted([mine, theirs, far, "inbox"])]
