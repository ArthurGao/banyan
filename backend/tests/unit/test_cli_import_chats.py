"""`banyan import-chats FILE` (design §15): parse an export and create the run in-process; the
learner chooses and starts it on the Import page. SQLite only: the CLI uses the app's schema, which
on the dev PostgreSQL is the real one."""

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import func, select
from typer.testing import CliRunner

from banyan.bootstrap import ensure_schema
from banyan.cli import app
from banyan.models import ImportRun
from banyan.storage.db import engine_scope
from tests.unit.chat_import_samples import chatgpt_linear, export_zip


@pytest.fixture
def env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    url = f"sqlite+aiosqlite:///{tmp_path}/b.db"
    monkeypatch.setenv("BANYAN_DATABASE_URL", url)
    monkeypatch.setenv("BANYAN_API_TOKEN", "cli-test-token-0123456789")
    monkeypatch.setenv("BANYAN_FAKES", "true")
    monkeypatch.setenv("BANYAN_CHAT_IMPORT_ENABLED", "true")
    ensure_schema(url, "banyan")
    return url


async def _runs(url: str) -> int:
    async with engine_scope(url, schema="banyan") as engine, engine.connect() as conn:
        return await conn.scalar(select(func.count()).select_from(ImportRun)) or 0


def test_cli_import_creates_a_run(env: str, tmp_path: Path) -> None:
    path = export_zip(
        tmp_path, [chatgpt_linear("A", [("user", "q")]), chatgpt_linear("B", [("user", "r")])]
    )
    result = CliRunner().invoke(app, ["import-chats", str(path)])
    assert result.exit_code == 0, result.output
    assert "chatgpt: 2 conversations - 2 new, 0 continued, 0 edited, 0 unchanged" in result.output
    assert "Open Banyan > Import to choose and start (run " in result.output
    assert asyncio.run(_runs(env)) == 1


def test_cli_import_refuses_when_disabled(
    env: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BANYAN_CHAT_IMPORT_ENABLED", "false")
    path = export_zip(tmp_path, [chatgpt_linear("A", [("user", "q")])])
    result = CliRunner().invoke(app, ["import-chats", str(path)])
    assert result.exit_code == 2
    assert "BANYAN_CHAT_IMPORT_ENABLED" in result.output
    assert asyncio.run(_runs(env)) == 0


def test_cli_import_reports_an_unsupported_file(env: str, tmp_path: Path) -> None:
    path = tmp_path / "notes.json"
    path.write_text('{"not": "an export"}')
    result = CliRunner().invoke(app, ["import-chats", str(path)])
    assert result.exit_code == 1
    assert "unsupported_export" in result.output
    assert asyncio.run(_runs(env)) == 0


def test_cli_import_reports_an_unfinished_import(env: str, tmp_path: Path) -> None:
    path = export_zip(tmp_path, [chatgpt_linear("A", [("user", "q")])])
    assert CliRunner().invoke(app, ["import-chats", str(path)]).exit_code == 0
    result = CliRunner().invoke(app, ["import-chats", str(path)])
    assert result.exit_code == 1
    assert "import_active" in result.output
    assert asyncio.run(_runs(env)) == 1
