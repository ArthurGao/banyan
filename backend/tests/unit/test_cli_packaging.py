"""What the packaged build needs from the CLI (design §14, C4): a double-click with no arguments is
`banyan start`, `version` names the build, and `selfcheck` proves the package carries what a start
needs (FTS5 trigram in its SQLite, the roles template, the frontend)."""

import importlib.metadata
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from banyan import cli
from banyan.client import start


def test_a_double_click_starts() -> None:
    assert cli.packaged_args([]) == ["start"]
    assert cli.packaged_args(["serve", "--port", "1"]) == ["serve", "--port", "1"]


def test_version_names_the_build() -> None:
    result = CliRunner().invoke(cli.app, ["version"])
    assert result.exit_code == 0
    assert result.output.strip() == importlib.metadata.version("banyan")


def test_selfcheck_passes_with_everything_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "index.html").write_text("<div id=root></div>", encoding="utf-8")
    monkeypatch.setattr(start, "default_frontend_dist", lambda: tmp_path)
    result = CliRunner().invoke(cli.app, ["selfcheck"])
    assert result.exit_code == 0, result.output
    # What the fake-model smoke test skips, checked in the package itself: every module imports
    # (hidden imports), every prompt template compiles, the export template renders with its assets,
    # and the Claude driver's SDK is there.
    for line in (
        "sqlite fts5 trigram: ok", "roles template: ok", "modules: ok", "prompts: ok",
        "export: ok", "claude driver: ok",
    ):  # fmt: skip
        assert line in result.output


def test_selfcheck_fails_without_the_frontend(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(start, "default_frontend_dist", lambda: None)
    result = CliRunner().invoke(cli.app, ["selfcheck"])
    assert result.exit_code == 1
    assert "frontend: missing" in result.output


def test_banyan_loads_where_lite_aicli_cannot(tmp_path: Path) -> None:
    # lite-aicli imports fcntl at module level, so on Windows it cannot be imported at all. Banyan
    # must still load, start with fake models and run selfcheck there (lite-aicli only when used).
    script = """
import sys
class NoLiteAicli:
    def find_spec(self, name, path, target=None):
        if name == "lite_aicli" or name.startswith("lite_aicli."):
            raise ImportError("lite_aicli is not available here (as on Windows)")
sys.meta_path.insert(0, NoLiteAicli())
import banyan.main, banyan.client.start, banyan.client.aicli, banyan.cli
from banyan.client import selfcheck
selfcheck.WINDOWS = True
checks, notes = selfcheck.run()
assert checks["claude driver"] is True, notes  # not available yet on Windows: skipped, not failed
assert checks["modules"] is True, notes
print("ok")
"""
    command = [sys.executable, "-c", script]
    run = subprocess.run(command, capture_output=True, text=True, timeout=120)
    assert run.returncode == 0, run.stderr[-2000:]
    assert run.stdout.strip().endswith("ok")
