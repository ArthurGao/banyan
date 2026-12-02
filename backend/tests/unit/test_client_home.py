"""The client edition's data directory and settings (design §14): written once on the first start,
never overwritten after, and settings that refuse a server-edition setup."""

import os
import stat
from pathlib import Path

import pytest
from dotenv import dotenv_values
from pydantic import ValidationError

from banyan.client.home import data_dir, prepare
from banyan.config import Settings


def test_prepare_writes_a_client_env_once(tmp_path: Path) -> None:
    env = prepare(tmp_path)
    first = env.read_text(encoding="utf-8")
    values = dotenv_values(env)
    assert values["BANYAN_EDITION"] == "client"
    assert values["BANYAN_DATABASE_URL"] == f"sqlite+aiosqlite:///{tmp_path / 'banyan.db'}"
    assert values["BANYAN_KNOWLEDGE_DIR"] == str(tmp_path / "knowledge")
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    assert (tmp_path / "models.yaml").exists()
    assert "BANYAN_ROLES_FILE" not in values  # the client edition's roles follow the choice (C5)
    (tmp_path / "models.yaml").write_text("edited by hand", encoding="utf-8")
    prepare(tmp_path)
    assert env.read_text(encoding="utf-8") == first
    assert (tmp_path / "models.yaml").read_text(encoding="utf-8") == "edited by hand"


def test_each_home_gets_its_own_token(tmp_path: Path) -> None:
    a = Settings(_env_file=prepare(tmp_path / "a"))
    b = Settings(_env_file=prepare(tmp_path / "b"))
    assert len(a.api_token.get_secret_value()) >= 32
    assert a.api_token != b.api_token


def test_client_settings_from_the_prepared_env(tmp_path: Path) -> None:
    settings = Settings(_env_file=prepare(tmp_path))
    assert settings.edition == "client"
    assert settings.knowledge_dir == tmp_path / "knowledge"
    assert settings.roles_file is None  # roles come from models.yaml and the choice (C5)


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"database_url": "postgresql+asyncpg://u@h/db"}, "database_url"),
        ({"knowledge_dir": None}, "knowledge_dir"),
        ({"run_worker": False}, "run_worker"),
    ],
)
def test_client_settings_refuse_a_server_setup(
    tmp_path: Path, override: dict[str, object], field: str
) -> None:
    values: dict[str, object] = {
        "database_url": f"sqlite+aiosqlite:///{tmp_path}/b.db", "api_token": "t" * 32,
        "edition": "client", "knowledge_dir": tmp_path / "kb",
    } | override  # fmt: skip
    with pytest.raises(ValidationError, match=field):
        Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_banyan_home_overrides_the_data_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BANYAN_HOME", str(tmp_path / "home"))
    assert data_dir() == tmp_path / "home"
    monkeypatch.delenv("BANYAN_HOME")
    assert data_dir().name.lower() == "banyan"


def test_prepare_works_without_fchmod(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Windows has no os.fchmod before Python 3.13; the per-user folder is private there.
    monkeypatch.delattr(os, "fchmod", raising=False)
    env = prepare(tmp_path)
    assert Settings(_env_file=env).edition == "client"


def test_a_home_with_spaces_hashes_and_backslashes_round_trips(tmp_path: Path) -> None:
    home = tmp_path / "John Doe #1" / "a\\b"
    settings = Settings(_env_file=prepare(home))
    assert settings.knowledge_dir == home / "knowledge"
    assert settings.database_url == f"sqlite+aiosqlite:///{home / 'banyan.db'}"


def test_no_half_written_env_is_left_behind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = os.replace

    def crash(src: str, dst: str) -> None:
        raise OSError("power cut")

    monkeypatch.setattr(os, "replace", crash)
    with pytest.raises(OSError):
        prepare(tmp_path)
    monkeypatch.setattr(os, "replace", real)
    assert not (tmp_path / "banyan.env").exists()  # the next start writes it whole
    assert Settings(_env_file=prepare(tmp_path)).edition == "client"


def test_prepare_moves_the_old_shipped_gemini_models_to_antigravitys(tmp_path: Path) -> None:
    # 0.2.x shipped Gemini CLI's models; Gemini now runs through Antigravity CLI, which does not
    # know them. Only that exact shipped line is replaced: a line the learner edited is kept.
    old = "claude: {strong: my-own, cheap: claude-haiku-5-5}\n"
    old += "gemini: {strong: gemini-2.5-pro, cheap: gemini-2.5-flash}\n"
    (tmp_path / "models.yaml").write_text(old, encoding="utf-8")

    prepare(tmp_path)

    assert (tmp_path / "models.yaml").read_text(encoding="utf-8") == (
        "claude: {strong: my-own, cheap: claude-haiku-5-5}\n"
        "gemini: {strong: gemini-4-hydrogen-high, cheap: gemini-4-hydrogen-low}\n"
    )
    edited = "gemini: {strong: gemini-2.5-pro, cheap: my-pick}\n"
    (tmp_path / "models.yaml").write_text(edited, encoding="utf-8")
    prepare(tmp_path)
    assert (tmp_path / "models.yaml").read_text(encoding="utf-8") == edited


def test_the_template_names_antigravitys_gemini_models() -> None:
    from banyan.client.home import models_template

    assert "gemini: {strong: gemini-4-hydrogen-high, cheap: gemini-4-hydrogen-low}" in (
        models_template()
    )
