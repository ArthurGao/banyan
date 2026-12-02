"""Topics, the outline and branches over /v1 (design §5.1, §9), on the real test database."""

import uuid

import httpx

from banyan.llm import Role
from banyan.llm.fakes import FakeLLM
from banyan.models import Branch, BranchKind, Job, JobKind, Message, MessageRole, MessageStatus
from tests.conftest import (
    API_TOKEN,
    NOT_FRESH,
    Sessions,
    client_for,
    create_branch,
    create_node,
    create_topic,
    rows,
)


async def _outline(api: httpx.AsyncClient, topic_id: str) -> list[tuple[str | None, int, int, str]]:
    nodes = (await api.get(f"/v1/topics/{topic_id}")).json()["nodes"]
    titles = {n["id"]: n["title"] for n in nodes}
    rows = [(titles.get(n["parent_id"]), n["depth"], n["position"], n["title"]) for n in nodes]
    return sorted(rows, key=lambda r: (r[1], r[0] or "", r[2]))


async def test_creating_a_topic_queues_its_steward_collection(
    api: httpx.AsyncClient, db: Sessions
) -> None:
    topic = await create_topic(api, goal="pass the CKA", level="intermediate", language="en")
    assert (topic["outline_status"], topic["explain_mode"], topic["level"]) == (
        "draft", "manual", "intermediate",
    )  # fmt: skip
    jobs = await rows(db, Job)
    assert [(j.kind, j.idempotency_key, j.payload) for j in jobs] == [
        (JobKind.COLLECTION_ENSURE, f"collection_ensure:{topic['id']}", {"topic_id": topic["id"]})
    ]


async def test_topics_list_with_progress(api: httpx.AsyncClient) -> None:
    first = await create_topic(api, title="First")
    second = await create_topic(api, title="Second")
    node = await create_node(api, first["id"], "Pods")
    await create_node(api, first["id"], "Services")
    await api.patch(f"/v1/nodes/{node['id']}", json={"status": "done"})

    listed = (await api.get("/v1/topics")).json()
    assert [(t["id"], t["nodes"], t["done"]) for t in listed] == [
        (second["id"], 0, 0),
        (first["id"], 2, 1),
    ]


async def test_nodes_insert_at_a_position_and_siblings_renumber(api: httpx.AsyncClient) -> None:
    topic = await create_topic(api)
    pods = await create_node(api, topic["id"], "Pods")
    await create_node(api, topic["id"], "Services")
    await create_node(api, topic["id"], "Linux namespaces", position=0, origin="prerequisite")
    await create_node(api, topic["id"], "Pod IPs", parent_id=pods["id"])

    assert await _outline(api, topic["id"]) == [
        (None, 0, 0, "Linux namespaces"),
        (None, 0, 1, "Pods"),
        (None, 0, 2, "Services"),
        ("Pods", 1, 0, "Pod IPs"),
    ]


async def test_the_outline_is_at_most_three_levels(api: httpx.AsyncClient) -> None:
    topic = await create_topic(api)
    a = await create_node(api, topic["id"], "A")
    b = await create_node(api, topic["id"], "B", parent_id=a["id"])
    c = await create_node(api, topic["id"], "C", parent_id=b["id"])
    response = await api.post(
        f"/v1/topics/{topic['id']}/nodes", json={"title": "D", "parent_id": c["id"]}
    )
    assert response.status_code == 422
    assert response.headers["content-type"] == "application/problem+json"
    # Moving a two-level subtree under a depth-1 node would make it four levels deep.
    other = await create_node(api, topic["id"], "X")
    x1 = await create_node(api, topic["id"], "X1", parent_id=other["id"])
    moved = await api.post(f"/v1/nodes/{b['id']}/move", json={"parent_id": x1["id"], "position": 0})
    assert moved.status_code == 422


async def test_four_levels_when_configured(migrated_url: str) -> None:
    async with client_for(migrated_url, token=API_TOKEN, settings={"outline_max_levels": 4}) as api:
        topic = await create_topic(api)
        a = await create_node(api, topic["id"], "A")
        b = await create_node(api, topic["id"], "B", parent_id=a["id"])
        c = await create_node(api, topic["id"], "C", parent_id=b["id"])
        d = await create_node(api, topic["id"], "D", parent_id=c["id"])
        assert d["depth"] == 3
        fifth = await api.post(
            f"/v1/topics/{topic['id']}/nodes", json={"title": "E", "parent_id": d["id"]}
        )
        assert fifth.status_code == 422
        assert "4 levels" in fifth.json()["detail"]
        # A two-level subtree under a depth-1 node reaches the fourth level: allowed now.
        x = await create_node(api, topic["id"], "X")
        x1 = await create_node(api, topic["id"], "X1", parent_id=x["id"])
        p = await create_node(api, topic["id"], "P")
        await create_node(api, topic["id"], "P1", parent_id=p["id"])
        moved = await api.post(
            f"/v1/nodes/{p['id']}/move", json={"parent_id": x1["id"], "position": 0}
        )
        assert moved.status_code == 200, moved.text
        # B with C and D under X1 would be five levels.
        too_deep = await api.post(
            f"/v1/nodes/{b['id']}/move", json={"parent_id": x1["id"], "position": 0}
        )
        assert too_deep.status_code == 422
        detail = (await api.get(f"/v1/topics/{topic['id']}")).json()
        assert detail["max_levels"] == 4
        assert {n["title"]: n["depth"] for n in detail["nodes"]} == {
            "A": 0, "B": 1, "C": 2, "D": 3, "X": 0, "X1": 1, "P": 2, "P1": 3,
        }  # fmt: skip


async def test_lowering_the_limit_keeps_deeper_nodes_but_allows_no_new_ones(
    migrated_url: str,
) -> None:
    async with client_for(migrated_url, token=API_TOKEN, settings={"outline_max_levels": 4}) as api:
        topic = await create_topic(api)
        a = await create_node(api, topic["id"], "A")
        b = await create_node(api, topic["id"], "B", parent_id=a["id"])
        c = await create_node(api, topic["id"], "C", parent_id=b["id"])
        await create_node(api, topic["id"], "D", parent_id=c["id"])
        c2 = await create_node(api, topic["id"], "C2", parent_id=b["id"])
    async with client_for(migrated_url, token=API_TOKEN) as api:  # back to three levels
        detail = (await api.get(f"/v1/topics/{topic['id']}")).json()
        assert detail["max_levels"] == 3
        assert {n["title"]: n["depth"] for n in detail["nodes"]}["D"] == 3
        added = await api.post(
            f"/v1/topics/{topic['id']}/nodes", json={"title": "E", "parent_id": c2["id"]}
        )
        assert added.status_code == 422
        # Moves that make nothing deeper still work: reordering A, or D among its siblings.
        reordered = await api.post(
            f"/v1/nodes/{a['id']}/move", json={"parent_id": None, "position": 0}
        )
        assert reordered.status_code == 200, reordered.text
        d = next(n for n in detail["nodes"] if n["title"] == "D")
        kept = await api.post(
            f"/v1/nodes/{d['id']}/move", json={"parent_id": c["id"], "position": 0}
        )
        assert kept.status_code == 200, kept.text
        deeper = await api.post(
            f"/v1/nodes/{c2['id']}/move", json={"parent_id": c["id"], "position": 0}
        )
        assert deeper.status_code == 422


async def test_promote_takes_only_its_subtree_and_demote_nests_it(api: httpx.AsyncClient) -> None:
    topic = await create_topic(api)
    a = await create_node(api, topic["id"], "A")
    await create_node(api, topic["id"], "B")
    a1 = await create_node(api, topic["id"], "A1", parent_id=a["id"])
    a2 = await create_node(api, topic["id"], "A2", parent_id=a["id"])
    a3 = await create_node(api, topic["id"], "A3", parent_id=a["id"])
    await create_node(api, topic["id"], "A2a", parent_id=a2["id"])

    # Promote A2: right after its parent A; A3 stays under A (OneNote, owner 2026-12-03).
    promoted = await api.post(f"/v1/nodes/{a2['id']}/move", json={"parent_id": None, "position": 1})
    assert promoted.status_code == 200, promoted.text
    assert await _outline(api, topic["id"]) == [
        (None, 0, 0, "A"),
        (None, 0, 1, "A2"),
        (None, 0, 2, "B"),
        ("A", 1, 0, "A1"),
        ("A", 1, 1, "A3"),
        ("A2", 1, 0, "A2a"),
    ]
    # Demote A3: last child of the sibling before it, A1.
    demoted = await api.post(
        f"/v1/nodes/{a3['id']}/move", json={"parent_id": a1["id"], "position": 0}
    )
    assert demoted.status_code == 200, demoted.text
    assert ("A1", 2, 0, "A3") in await _outline(api, topic["id"])


async def test_moving_a_node_carries_its_subtree_and_renumbers(api: httpx.AsyncClient) -> None:
    topic = await create_topic(api)
    a = await create_node(api, topic["id"], "A")
    b = await create_node(api, topic["id"], "B")
    a1 = await create_node(api, topic["id"], "A1", parent_id=a["id"])
    await create_node(api, topic["id"], "A1a", parent_id=a1["id"])

    moved = await api.post(f"/v1/nodes/{a1['id']}/move", json={"parent_id": None, "position": 1})
    assert moved.status_code == 200, moved.text
    assert await _outline(api, topic["id"]) == [
        (None, 0, 0, "A"),
        (None, 0, 1, "A1"),
        (None, 0, 2, "B"),
        ("A1", 1, 0, "A1a"),
    ]
    under_itself = await api.post(
        f"/v1/nodes/{a['id']}/move", json={"parent_id": a["id"], "position": 0}
    )
    assert under_itself.status_code == 422
    assert b["id"]


async def test_deleting_a_node_returns_its_proposed_entries_and_renumbers(
    api: httpx.AsyncClient, db: Sessions
) -> None:
    topic = await create_topic(api)
    a = await create_node(api, topic["id"], "A")
    await create_node(api, topic["id"], "B")
    child = await create_node(api, topic["id"], "A1", parent_id=a["id"])
    async with db() as s:
        branch = Branch(node_id=uuid.UUID(child["id"]), kind=BranchKind.MAIN, title="A1")
        s.add(branch)
        await s.flush()
        s.add(
            Message(
                branch_id=branch.id,
                role=MessageRole.ASSISTANT,
                status=MessageStatus.DONE,
                proposed_entry_ids=["e2", "e1"],
            )
        )
        await s.commit()

    deleted = await api.delete(f"/v1/nodes/{a['id']}")
    assert deleted.json() == {"proposed_entry_ids": ["e1", "e2"]}
    assert await _outline(api, topic["id"]) == [(None, 0, 0, "B")]
    assert (await api.get(f"/v1/nodes/{child['id']}")).status_code == 404


async def test_confirming_the_outline(api: httpx.AsyncClient) -> None:
    topic = await create_topic(api)
    url = f"/v1/topics/{topic['id']}/outline/confirm"
    assert (await api.post(url, json={})).status_code == 422  # empty outline
    await create_node(api, topic["id"], "A")
    confirmed = await api.post(url, json={"explain_mode": "prefetch"})
    assert (confirmed.json()["outline_status"], confirmed.json()["explain_mode"]) == (
        "confirmed", "prefetch",
    )  # fmt: skip
    assert (await api.post(url, json={})).status_code == 409


async def test_branches_are_created_moved_closed_and_read(api: httpx.AsyncClient) -> None:
    topic = await create_topic(api)
    a = await create_node(api, topic["id"], "A")
    b = await create_node(api, topic["id"], "B")
    created = await api.post(f"/v1/nodes/{a['id']}/branches", json={"title": "Why?"})
    branch = created.json()
    assert (created.status_code, branch["kind"]) == (201, "question")

    patched = await api.patch(
        f"/v1/branches/{branch['id']}", json={"node_id": b["id"], "closed": True}
    )
    assert patched.json()["node_id"] == b["id"]
    assert patched.json()["closed_at"] is not None
    detail = (await api.get(f"/v1/nodes/{b['id']}")).json()
    assert [x["id"] for x in detail["branches"]] == [branch["id"]]
    assert detail["explanation"] is None
    assert (await api.get(f"/v1/branches/{branch['id']}")).json()["messages"] == []
    assert (await api.get(f"/v1/branches/{branch['id']}/messages/latest")).status_code == 404


async def test_unknown_ids_are_404_problems(api: httpx.AsyncClient) -> None:
    for url in (f"/v1/topics/{uuid.uuid4()}", f"/v1/nodes/{uuid.uuid4()}",
                f"/v1/branches/{uuid.uuid4()}"):  # fmt: skip
        response = await api.get(url)
        assert response.status_code == 404
        assert response.json()["title"] == "not_found"


async def test_the_explain_mode_can_change_after_confirming(api: httpx.AsyncClient) -> None:
    # Design §5.1 step 5: the mode is chosen at confirmation and can be changed at any time.
    topic = await create_topic(api)
    await create_node(api, topic["id"], "A")
    await api.post(f"/v1/topics/{topic['id']}/outline/confirm", json={"explain_mode": "prefetch"})
    changed = await api.patch(f"/v1/topics/{topic['id']}", json={"explain_mode": "manual"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["explain_mode"] == "manual"
    assert (await api.get(f"/v1/topics/{topic['id']}")).json()["topic"]["explain_mode"] == "manual"


async def test_a_topic_lists_the_question_branches_of_its_nodes(
    api: httpx.AsyncClient, fake_llm: FakeLLM
) -> None:
    """For the outline pane (design §11.2): each node's branches in the order they were asked;
    the explanation's own `main` branch and other topics' branches are not among them."""
    fake_llm.script(Role.JUDGE_FRESHNESS, NOT_FRESH)
    fake_llm.script(Role.NODE_EXPLAIN, "Explained.")
    topic = await create_topic(api)
    pods = await create_node(api, topic["id"], "Pods")
    services = await create_node(api, topic["id"], "Services")
    await api.post(f"/v1/nodes/{pods['id']}/explain")  # makes the node's main branch
    first = await create_branch(api, services["id"], "Why a virtual IP?")
    second = await create_branch(api, pods["id"], "What is a sidecar?")
    third = await create_branch(api, services["id"], "Headless?")
    await api.patch(f"/v1/branches/{third}", json={"closed": True})
    other = await create_topic(api)
    elsewhere = await create_node(api, other["id"], "Elsewhere")
    await create_branch(api, elsewhere["id"], "Not this topic")

    branches = (await api.get(f"/v1/topics/{topic['id']}")).json()["branches"]
    assert [(b["id"], b["node_id"], b["title"], b["kind"]) for b in branches] == [
        (first, services["id"], "Why a virtual IP?", "question"),
        (second, pods["id"], "What is a sidecar?", "question"),
        (third, services["id"], "Headless?", "question"),
    ]
    assert [b["closed_at"] is not None for b in branches] == [False, False, True]
    assert (await api.get(f"/v1/topics/{other['id']}")).json()["branches"][0]["title"] == (
        "Not this topic"
    )


async def test_a_topic_is_explained_in_english_unless_asked_otherwise(
    api: httpx.AsyncClient,
) -> None:
    # English is the default (owner 2026-12-01); the new-topic dialog sends the UI language.
    assert (await create_topic(api))["language"] == "en"
    assert (await create_topic(api, language="zh"))["language"] == "zh"
