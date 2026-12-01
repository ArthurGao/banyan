"""What `banyan selfcheck` proves about a packaged build (design §14, C4): the things a start with
fake models never touches, so a missing hidden import or data file would only show when a learner
asks a question."""

import importlib
import pkgutil
import sqlite3
import sys
import tempfile
from datetime import UTC, datetime
from importlib import resources
from pathlib import Path

from jinja2 import Environment, TemplateError

from banyan.client import start as client_start
from banyan.client.home import ROLES_FILE

# Windows: lite-aicli cannot be imported there yet (fcntl at import); its checks are skipped and the
# start says so (banyan.client.start). Module-level, so a test can set it.
WINDOWS = sys.platform == "win32"
# lite-aicli's parts the client edition uses (its connector and hub need extras it does not ship).
LITE_AICLI_USED = (
    "lite_aicli.local", "lite_aicli.upstreams", "lite_aicli.drivers", "lite_aicli.doctor",
)  # fmt: skip


def run() -> tuple[dict[str, bool], list[str]]:
    """(each check and whether it passed, notes on what failed)."""
    notes: list[str] = [f"sqlite {sqlite3.sqlite_version}"]
    checks = {
        "sqlite fts5 trigram": _trigram(),
        "roles template": resources.files("banyan.client").joinpath(ROLES_FILE).is_file(),
        "frontend": client_start.default_frontend_dist() is not None,
        "modules": _imports_all(notes),
        "prompts": _prompts_compile(notes),
        "export": _export_renders(notes),
        "claude driver": True if WINDOWS else _claude_driver(),
    }
    return checks, notes


def _trigram() -> bool:
    from banyan.knowledge.index import Index

    with tempfile.TemporaryDirectory() as tmp:
        try:  # the knowledge base's own index: FTS5 with the trigram tokenizer
            Index(Path(tmp) / "index.sqlite").close()
        except sqlite3.Error:
            return False
    return True


def _imports_all(notes: list[str]) -> bool:
    import banyan

    names = [m.name for m in pkgutil.walk_packages(banyan.__path__, "banyan.")]
    if WINDOWS:
        notes.append("lite-aicli: not on Windows yet (answers through Claude Code need it)")
    else:
        import lite_aicli

        names += [
            m.name
            for m in pkgutil.walk_packages(lite_aicli.__path__, "lite_aicli.")
            if m.name.startswith(LITE_AICLI_USED)
        ]
    ok = True
    for name in names:
        try:
            importlib.import_module(name)
        except Exception as exc:
            notes.append(f"cannot import {name} ({type(exc).__name__}: {exc})")
            ok = False
    return ok


def _prompts_compile(notes: list[str]) -> bool:
    env = Environment(autoescape=False)
    try:
        templates = [
            p for p in resources.files("banyan.prompts").iterdir() if p.name.endswith(".j2")
        ]
        for template in templates:
            env.parse(template.read_text(encoding="utf-8"))
    except (OSError, TemplateError) as exc:
        notes.append(f"prompt template: {exc}")
        return False
    return bool(templates)


def _export_renders(notes: list[str]) -> bool:
    from banyan.export.render import ExportNode, render_study_guide

    try:
        html = render_study_guide(
            topic_title="selfcheck", goal=None,
            nodes=[ExportNode(title="n", depth=0, summary=None, notes=None, version=1)],
            sources={"llm": 1}, generated_at=datetime.now(UTC),
        )  # fmt: skip
    except Exception as exc:
        notes.append(f"export: {type(exc).__name__}: {exc}")
        return False
    return "katex" in html


def _claude_driver() -> bool:
    try:
        import claude_agent_sdk  # noqa: F401
        import lite_aicli.drivers.claude  # noqa: F401
    except ImportError:
        return False
    return True
