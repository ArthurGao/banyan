"""The FastAPI application.

`build_app()` is its shape (routes, the OpenAPI contract); `create_app()` adds the runtime
resources from settings and is what `banyan serve` runs.
"""

import asyncio
import dataclasses
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from sqlalchemy.ext.asyncio import AsyncEngine
from starlette.routing import Mount
from starlette.types import ASGIApp, Receive, Scope, Send

from banyan.api import aicli, errors, system, v1
from banyan.config import LOCAL_AICLI, Settings
from banyan.jobs.runner import Activity
from banyan.knowledge import LocalKnowledge
from banyan.llm import RoleClient, load_roles
from banyan.llm.fakes import FakeLLM, demo_answers
from banyan.llm.roles import CHAT_IMPORT_ROLES
from banyan.pipeline.types import CHARS_PER_TOKEN
from banyan.services.answers import RunningAnswers
from banyan.services.llm_choice import LlmChooser
from banyan.steward import FakeSteward, HttpStewardClient, StewardClient
from banyan.storage.db import create_engine, session_factory
from banyan.tools.fetch import Fetcher
from banyan.tools.search.tavily import TavilySearch
from banyan.tools.web import Web, demo_web
from banyan.worker.connector import Connector
from banyan.worker.context import WorkerContext
from banyan.worker.run import run as run_worker
from banyan.worker.run import watch_connector
from banyan.worker.sweep import sweep_stale_streams

log = logging.getLogger("banyan")
LOOPBACK_HOSTS = ["127.0.0.1", "localhost"]  # Starlette compares the host without its port

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


def build_app(lifespan: Lifespan | None = None) -> FastAPI:
    app = FastAPI(
        title="Banyan",
        version="0.2.4",
        lifespan=lifespan,
        # operationId = the route function's name, so the frontend's generated client reads well.
        generate_unique_id_function=lambda route: route.name,
    )
    errors.install(app)
    app.include_router(system.router)
    app.include_router(v1.router)
    return app


def create_app(
    settings: Settings | None = None,
    *,
    steward: StewardClient | None = None,
    llm: RoleClient | None = None,
    web: Web | None = None,
    aicli_local: ASGIApp | None = None,
    llm_choice: LlmChooser | None = None,
) -> FastAPI:
    """`steward`, `llm` and `web` replace the clients built from settings (tests pass fakes).
    `aicli_local`: lite-aicli's local entrance, served at /_aicli (client edition, design §14).
    `llm_choice`: the settings page's choice of AI CLI (client edition, C5); it swaps the roles of
    `llm`, so the two are given together."""
    resolved = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with worker_context(resolved, steward=steward, llm=llm, web=web) as (engine, ctx):
            app.state.settings = resolved
            app.state.engine = engine
            app.state.sessions = ctx.sessions
            app.state.llm = ctx.llm
            app.state.role_status = _status(configured=True, faked=resolved.fakes and llm is None)
            app.state.steward = ctx.steward
            app.state.web = ctx.web
            app.state.search_status = _status(
                configured=ctx.web is not None, faked=resolved.fakes and web is None
            )
            stop = asyncio.Event()
            tasks = []
            if (hub := app.state.hub) is not None:
                # The worker sees the connector; paused jobs resume when it connects (§7.1).
                connector = Connector(
                    aicli.online(hub, resolved),
                    aicli.serves(ctx.llm, resolved),
                )
                ctx = dataclasses.replace(ctx, connector=connector)
                tasks.append(watch_connector(ctx, activity, stop))
            if resolved.run_worker:
                tasks.append(
                    asyncio.create_task(run_worker(ctx, stop, activity), name="job worker")
                )
            try:
                yield
            finally:
                # Answers outlive their requests (design §9): nothing else ends them now.
                await app.state.running.stop_all()
                stop.set()
                for task, result in zip(
                    tasks, await asyncio.gather(*tasks, return_exceptions=True), strict=True
                ):
                    if isinstance(result, BaseException) and not isinstance(
                        result, asyncio.CancelledError
                    ):
                        log.error("%s ended with %s: %s", task.get_name(),
                                  type(result).__name__, result)  # fmt: skip

    app = build_app(lifespan)
    activity = Activity(resolved.worker_idle_after_s)
    app.state.activity = activity
    app.state.running = RunningAnswers()
    app.state.llm_choice = llm_choice
    app.add_middleware(WakesWorker, activity=activity)
    if resolved.cors_origins:
        # Outermost, so a preflight is answered before the token check.
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved.cors_origins,
            allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"],
            allow_headers=["Authorization", "Content-Type", "Accept", "Last-Event-ID"],
            max_age=600,
        )
    if resolved.edition == "client" or aicli_local is not None:
        # Only this computer may call it: a page on any other host name (DNS rebinding) is refused.
        # Also whenever lite-aicli's entrance is served, whatever banyan.env says.
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOOPBACK_HOSTS)
    # Before the app shell: its catch-all would answer /aicli/... otherwise.
    aicli.mount(app, resolved)
    if aicli_local is not None:
        app.mount(LOCAL_AICLI, aicli_local)
    if resolved.frontend_dist is not None:
        serve_frontend(app, resolved.frontend_dist)
    return app


class WakesWorker:
    """Every request counts as activity, so an idle worker wakes up and polls again (pure ASGI:
    SSE streams pass through untouched)."""

    def __init__(self, app: ASGIApp, activity: Activity) -> None:
        self.app, self.activity = app, activity

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            self.activity.touch()
        await self.app(scope, receive, send)


BUILT_ASSETS = "assets"  # Vite's build.assetsDir


def serve_frontend(app: FastAPI, dist: Path) -> None:
    """The built frontend from this process, one origin with the API (no CORS, one address on
    the phone): a file that exists is served as it is; any other page is the app shell
    (`index.html`), which routes on the client. Paths under the API's own first segments (`v1`,
    `health`, the docs, mounted apps such as `/aicli`…) stay the API's, so an unknown API path is
    its 404, never the shell. So does a missing file under the build's hashed assets: a page open
    since before a deploy asks for the old build's chunk, and the shell is not that chunk."""
    root = dist.resolve()
    index = root / "index.html"
    # From the API's own description (included routers are not flattened into app.routes),
    # plus the pages that describe it.
    described = [*app.openapi()["paths"], app.openapi_url, app.docs_url, app.redoc_url]
    described += [route.path for route in app.routes if isinstance(route, Mount)]  # the hub
    owned = {first for path in described if path and (first := path.strip("/").split("/")[0])}

    @app.get("/{path:path}", include_in_schema=False)
    async def frontend(path: str) -> FileResponse:
        first = path.split("/")[0]
        if first in owned:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        wanted = (root / path).resolve()
        if wanted.is_relative_to(root) and wanted.is_file():
            return FileResponse(wanted)
        if first == BUILT_ASSETS:
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        return FileResponse(index)


@asynccontextmanager
async def worker_context(
    settings: Settings,
    *,
    steward: StewardClient | None = None,
    llm: RoleClient | None = None,
    web: Web | None = None,
) -> AsyncIterator[tuple[AsyncEngine, WorkerContext]]:
    """The database, the role client and steward, for the API and for `banyan worker`. Answers
    left streaming by a process that died are failed first (design §9)."""
    engine = create_engine(
        settings.database_url,
        schema=settings.db_schema,
        connect_timeout_s=settings.db_connect_timeout_s,
    )
    owned = _knowledge_from(settings) if steward is None and not settings.fakes else None
    ctx = WorkerContext(
        sessions=session_factory(engine),
        llm=llm or _llm_from(settings),
        steward=steward or owned or (FakeSteward() if settings.fakes else None),
        settings=settings,
        web=web or _web_from(settings),
    )
    try:
        try:
            await sweep_stale_streams(ctx.sessions, older_than_s=settings.stream_stale_s)
        except Exception:
            # Best effort: an unreachable or unmigrated database must not stop the API from starting
            # (/health reports it); the worker sweeps again every minute.
            log.warning("could not sweep interrupted answers at startup", exc_info=True)
        yield engine, ctx
    finally:
        if owned is not None:
            await owned.aclose()
        await engine.dispose()


def _llm_from(settings: Settings) -> RoleClient:
    if settings.fakes:
        log.warning("BANYAN_FAKES is on: every role answers from FakeLLM and steward is a fake")
        fake = FakeLLM(default=demo_answers, delay_s=settings.fake_delay_s)
        return fake.client(timeout_s=settings.role_timeout_s)
    if settings.roles_file is None:
        raise RuntimeError("BANYAN_ROLES_FILE is not set (or set BANYAN_FAKES=1 for development)")
    config = load_roles(
        settings.roles_file, require=CHAT_IMPORT_ROLES if settings.chat_import_enabled else ()
    )
    return RoleClient.from_config(config, timeout_s=settings.role_timeout_s)


def _status(*, configured: bool, faked: bool) -> str:
    """A component's /health state from how it was built (no probe)."""
    return "not_configured" if not configured else "fake" if faked else "ok"


def _web_from(settings: Settings) -> Web | None:
    if settings.fakes:
        return demo_web()
    if settings.search_provider is None:
        return None
    assert settings.search_api_key is not None  # Settings requires it with a provider
    fetcher = Fetcher(
        max_bytes=settings.fetch_max_bytes,
        max_chars=settings.fetch_max_tokens * CHARS_PER_TOKEN,
        allow_private=settings.allow_private_urls,
    )
    return Web(TavilySearch(settings.search_api_key), fetcher, settings.search_max_results)


def _knowledge_from(settings: Settings) -> HttpStewardClient | LocalKnowledge | None:
    """The knowledge backend: the local Markdown folder (client edition) or steward (server)."""
    if settings.knowledge_dir is not None:
        return LocalKnowledge(settings.knowledge_dir)
    if settings.steward_url is None:
        return None
    # Settings guarantees both keys once the URL is set.
    assert settings.steward_api_key is not None and settings.steward_review_key is not None
    return HttpStewardClient.connect(
        settings.steward_url,
        api_key=settings.steward_api_key.get_secret_value(),
        review_key=settings.steward_review_key.get_secret_value(),
        timeout_s=settings.steward_timeout_s,
    )
