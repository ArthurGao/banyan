"""`banyan migrate` on SQLite (client edition) only goes to head: the revisions before the SQLite
baseline are PostgreSQL DDL and would fail with obscure errors."""

from pathlib import Path

import pytest
from typer.testing import CliRunner

from banyan.cli import app


def test_sqlite_migrate_refuses_an_explicit_revision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BANYAN_DATABASE_URL", f"sqlite+aiosqlite:///{tmp_path}/b.db")
    monkeypatch.setenv("BANYAN_API_TOKEN", "cli-test-token-0123456789")
    monkeypatch.setenv("BANYAN_FAKES", "true")
    result = CliRunner().invoke(app, ["migrate", "--revision", "0005"])
    assert result.exit_code == 2
    assert "SQLite" in result.output and "head" in result.output
    assert not (tmp_path / "b.db").exists()
