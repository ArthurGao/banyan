"""Deployment knobs (design §11, deploy/oracle): cross-origin frontend, an idle worker woken by
requests, the connect timeout for a database that scales to zero."""

import pytest

from banyan.llm.fakes import FakeLLM
from banyan.main import create_app
from banyan.steward.fake import FakeSteward
from tests.conftest import app_client, settings_for

ORIGIN = "https://banyan.example.vercel.app"


def app_with(url: str, **changes: object):  # type: ignore[no-untyped-def]
    settings = settings_for(url).model_copy(update=changes)
    return create_app(settings, steward=FakeSteward(), llm=FakeLLM().client())


async def test_no_cors_headers_by_default(migrated_url: str) -> None:
    async with app_client(app_with(migrated_url)) as client:
        r = await client.options(
            "/v1/topics", headers={"Origin": ORIGIN, "Access-Control-Request-Method": "GET"}
        )
        assert "access-control-allow-origin" not in r.headers


async def test_the_configured_origin_may_call_with_a_bearer_token(migrated_url: str) -> None:
    async with app_client(app_with(migrated_url, cors_origins=[ORIGIN])) as client:
        r = await client.options(
            "/v1/topics/x/ask",
            headers={"Origin": ORIGIN, "Access-Control-Request-Method": "POST",
                     "Access-Control-Request-Headers": "authorization, content-type"},
        )  # fmt: skip
        assert r.status_code == 200
        assert r.headers["access-control-allow-origin"] == ORIGIN
        assert {"authorization", "content-type"} <= {
            h.strip().lower() for h in r.headers["access-control-allow-headers"].split(",")
        }
        foreign = await client.options(
            "/v1/topics",
            headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "GET"},
        )
        assert "access-control-allow-origin" not in foreign.headers


async def test_a_request_wakes_an_idle_worker(migrated_url: str) -> None:
    app = app_with(migrated_url, worker_idle_after_s=0.05)
    async with app_client(app) as client:
        activity = app.state.activity
        assert activity.idle_after_s == 0.05
        import asyncio

        await asyncio.sleep(0.1)
        assert not activity.active
        await client.get("/health")
        assert activity.active


@pytest.mark.parametrize("value", [0, -1])
def test_the_idle_window_must_be_positive(migrated_url: str, value: float) -> None:
    from pydantic import ValidationError

    from banyan.config import Settings

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None, database_url=migrated_url, api_token="x" * 16, worker_idle_after_s=value
        )
