"""The local knowledge base (client edition) is chosen by BANYAN_KNOWLEDGE_DIR and never mixed with
steward."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from banyan.config import Settings
from banyan.knowledge import LocalKnowledge
from banyan.llm.fakes import FakeLLM
from banyan.main import create_app
from tests.conftest import app_client

TOKEN = "t" * 16


def test_knowledge_dir_and_steward_url_do_not_mix(tmp_path: Path) -> None:
    with pytest.raises(ValidationError, match="knowledge_dir"):
        Settings(
            _env_file=None, database_url="sqlite+aiosqlite:///unused.db", api_token=TOKEN,
            knowledge_dir=tmp_path, steward_url="http://127.0.0.1:8600",
            steward_api_key="k", steward_review_key="r",
        )  # fmt: skip


async def test_the_app_uses_local_knowledge_when_a_dir_is_set(tmp_path: Path) -> None:
    settings = Settings(
        _env_file=None, database_url=f"sqlite+aiosqlite:///{tmp_path}/b.db", api_token=TOKEN,
        knowledge_dir=tmp_path / "kb", run_worker=False,
    )  # fmt: skip
    app = create_app(settings, llm=FakeLLM().client())
    async with app_client(app):
        assert isinstance(app.state.steward, LocalKnowledge)
        assert app.state.steward.root == tmp_path / "kb"
