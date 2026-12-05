"""`banyan` command line: serve, worker, migrate, openapi, import-chats."""

import json
from pathlib import Path
from typing import Any

import typer
import uvicorn
from alembic import command
from sqlalchemy.engine import make_url

from banyan.bootstrap import alembic_config, ensure_schema
from banyan.config import ONE_PROCESS, Settings
from banyan.storage.db import is_sqlite

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8800, reload: bool = False) -> None:
    """Run the HTTP API."""
    uvicorn.run("banyan.main:create_app", factory=True, host=host, port=port, reload=reload)


@app.command()
def version() -> None:
    """Print this build's version."""
    import importlib.metadata

    typer.echo(importlib.metadata.version("banyan"))


@app.command()
def selfcheck() -> None:
    """Check that this build carries what `banyan start` needs (the packaged client edition)."""
    from banyan.client.selfcheck import run

    checks, notes = run()
    for line in notes:
        typer.echo(f"  {line}")
    for name, ok in checks.items():
        typer.echo(f"{name}: {'ok' if ok else 'missing'}")
    raise typer.Exit(0 if all(checks.values()) else 1)


def packaged_args(argv: list[str]) -> list[str]:
    """The packaged build is started by a double-click, with no arguments: that means `start`."""
    return argv or ["start"]


def packaged_main() -> None:
    """Entry point of the packaged client edition (packaging/entry.py)."""
    import sys

    app(args=packaged_args(sys.argv[1:]), prog_name="banyan")


@app.command()
def start(
    port: int | None = typer.Option(None, help="Default: 8800, or the next free port; 0: any"),
    browser: bool = typer.Option(True, help="Open the browser once Banyan is up"),
) -> None:
    """Start Banyan on this computer (the client edition, design §14): first run included."""
    from banyan.client.home import data_dir
    from banyan.client.start import start as run_client

    raise typer.Exit(run_client(data_dir(), port=port, open_browser=browser))


@app.command()
def worker() -> None:
    """Run the job worker on its own (set BANYAN_RUN_WORKER=false on `banyan serve`)."""
    import asyncio
    import signal

    from banyan.main import worker_context
    from banyan.worker.run import run

    settings = Settings()
    if settings.edition == "client":  # one process next to SQLite (design §14)
        typer.echo(
            "banyan worker: the client edition runs its worker inside `banyan start`", err=True
        )
        raise typer.Exit(2)
    if settings.aicli_tokens_file is not None:  # the hub lives in `banyan serve` (design §7.1)
        typer.echo(f"banyan worker: {ONE_PROCESS}", err=True)
        raise typer.Exit(2)

    async def main() -> None:
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        async with worker_context(settings) as (_, ctx):
            await run(ctx, stop)

    asyncio.run(main())


@app.command()
def migrate(revision: str = "head") -> None:
    """Apply database migrations up to REVISION."""
    settings = Settings()
    if revision != "head" and is_sqlite(settings.database_url):
        # Revisions before the SQLite baseline are PostgreSQL DDL (banyan.bootstrap).
        typer.echo("On SQLite, migrate only goes to head (the client edition starts there).")
        raise typer.Exit(2)
    if revision == "head":
        # SQLite (client edition): create_all + stamp the first time.
        ensure_schema(settings.database_url, settings.db_schema)
    else:
        command.upgrade(alembic_config(settings.database_url, settings.db_schema), revision)
    typer.echo(f"Migrated {make_url(settings.database_url).render_as_string()} to {revision}")


@app.command("import-chats")
def import_chats(file: Path) -> None:
    """Read a Claude.ai or ChatGPT export (zip or conversations.json) and create an import run;
    choose the conversations and start it on Banyan's Import page (design §15)."""
    import asyncio

    from banyan.errors import BanyanError
    from banyan.importing.chats import ExportError, ParsedExport, read_export
    from banyan.services import chat_imports
    from banyan.storage.db import engine_scope, session_factory

    settings = Settings()
    if not settings.chat_import_enabled:
        typer.echo("banyan import-chats: chat import is off (BANYAN_CHAT_IMPORT_ENABLED=false)")
        raise typer.Exit(2)

    async def main(parsed: ParsedExport) -> tuple[str, dict[str, Any]]:
        async with engine_scope(settings.database_url, schema=settings.db_schema) as engine:
            async with session_factory(engine)() as s:
                run = await chat_imports.create_run(
                    s, parsed, token_budget=settings.bulk_max_tokens,
                    group_batch=settings.chat_import_group_batch,
                )  # fmt: skip
                return str(run.id), run.stats

    try:
        parsed = read_export(file, max_bytes=settings.chat_import_max_bytes)
        run_id, stats = asyncio.run(main(parsed))
    except (ExportError, BanyanError) as e:
        typer.echo(f"banyan import-chats: {e.code}: {e.detail}")
        raise typer.Exit(1) from e
    states = ", ".join(f"{stats[k]} {k}" for k in chat_imports.STATES)
    typer.echo(f"{parsed.provider}: {stats['total']} conversations - {states}")
    if stats["unparseable"]:
        typer.echo(f"{len(stats['unparseable'])} could not be read (listed on the Import page)")
    typer.echo(f"Open Banyan > Import to choose and start (run {run_id})")


@app.command()
def openapi() -> None:
    """Print the OpenAPI spec (sorted keys) for the frontend's generated client."""
    from banyan.main import build_app

    spec = build_app().openapi()
    typer.echo(json.dumps(spec, indent=2, sort_keys=True, ensure_ascii=False))
