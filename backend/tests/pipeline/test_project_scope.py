"""Retrieval scopes with projects (design §6.2 step 1): node, topic, project, every topic."""

from banyan.llm import Role
from banyan.llm.fakes import FakeLLM
from banyan.steward import FakeSteward
from tests.conftest import NOT_FRESH
from tests.pipeline.helpers import ANSWER, Run, ask_input


async def _collections(**changes: object) -> list[object]:
    fake = FakeLLM({Role.JUDGE_FRESHNESS: [NOT_FRESH], Role.ANSWER_COMPOSE: [ANSWER]})
    steward = FakeSteward()
    await Run(fake, steward)(ask_input(**changes))
    return [r["collections"] for r in steward.retrievals]


async def test_a_topic_in_a_project_searches_the_project_before_every_topic() -> None:
    inp = ask_input()
    mine, sibling, other = inp.collection, "topic-sibling", "topic-other"
    scopes = await _collections(
        collection=mine,
        project_collections=[mine, sibling],
        all_collections=[mine, sibling, other],
    )
    assert scopes == [
        [mine],
        [mine, "inbox"],
        [mine, sibling, "inbox"],
        [mine, sibling, other, "inbox"],
    ]


async def test_a_topic_outside_any_project_keeps_three_scopes() -> None:
    inp = ask_input()
    scopes = await _collections(
        collection=inp.collection, all_collections=[inp.collection, "topic-other"]
    )
    assert scopes == [
        [inp.collection],
        [inp.collection, "inbox"],
        [inp.collection, "topic-other", "inbox"],
    ]


async def test_a_project_of_one_topic_is_not_searched_again() -> None:
    inp = ask_input()
    scopes = await _collections(
        collection=inp.collection,
        project_collections=[inp.collection],
        all_collections=[inp.collection, "topic-other"],
    )
    assert scopes == [
        [inp.collection],
        [inp.collection, "inbox"],
        [inp.collection, "topic-other", "inbox"],
    ]


async def test_when_every_topic_is_in_the_project_every_topic_is_not_searched_again() -> None:
    inp = ask_input()
    both = [inp.collection, "topic-sibling"]
    scopes = await _collections(
        collection=inp.collection, project_collections=both, all_collections=both
    )
    assert scopes == [[inp.collection], [inp.collection, "inbox"], [*both, "inbox"]]
