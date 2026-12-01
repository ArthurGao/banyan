"""The client edition's roles go through lite-aicli (design §14): the provider's URL comes from the
environment (`banyan start` picks the port), and lite-aicli serves exactly the models the roles
file names — no model name in code (AGENTS.md rule 4)."""

from importlib import resources
from pathlib import Path

import pytest
from lite_aicli.upstreams.config import CliUpstreamConfig, load
from pydantic import ValidationError

from banyan.client.aicli import cli_models, write_config
from banyan.llm.config import ProviderConfig, load_roles


@pytest.fixture(autouse=True)
def _token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BANYAN_AICLI_TOKEN", "set by banyan start")


def _template(tmp_path: Path) -> Path:
    path = tmp_path / "roles.yaml"
    text = resources.files("banyan.client").joinpath("roles.yaml").read_text(encoding="utf-8")
    path.write_text(text, encoding="utf-8")
    return path


def test_the_template_is_a_valid_roles_file(tmp_path: Path) -> None:
    roles = load_roles(_template(tmp_path))
    assert roles.providers["aicli"].base_url_env == "BANYAN_AICLI_BASE_URL"


def test_the_url_comes_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = ProviderConfig(kind="openai_compatible", base_url_env="BANYAN_AICLI_BASE_URL")
    monkeypatch.setenv("BANYAN_AICLI_BASE_URL", "http://127.0.0.1:8801/_aicli/v1")
    assert provider.url() == "http://127.0.0.1:8801/_aicli/v1"
    monkeypatch.delenv("BANYAN_AICLI_BASE_URL")
    with pytest.raises(RuntimeError, match="BANYAN_AICLI_BASE_URL"):
        provider.url()


def test_a_fixed_url_and_an_env_url_do_not_mix() -> None:
    with pytest.raises(ValidationError, match="base_url"):
        ProviderConfig(kind="openai_compatible", base_url="http://x", base_url_env="Y")


def test_lite_aicli_serves_the_models_the_roles_name(tmp_path: Path) -> None:
    models = cli_models(load_roles(_template(tmp_path)))
    assert len(models) == 2 and all(m.startswith("claude-") for m in models)
    path = tmp_path / "aicli" / "config.toml"
    write_config(path, models)
    (upstream,) = load(path).upstreams
    assert isinstance(upstream, CliUpstreamConfig)
    assert (upstream.driver, upstream.models) == ("claude", models)
    assert (path.stat().st_mode & 0o777) == 0o600


def test_the_claude_driver_ships_with_banyan() -> None:
    # The client edition runs Claude Code through lite-aicli's claude extra: without it every start
    # stops at "claude extra not installed" (found in the owner's acceptance, 2026-12-01).
    import claude_agent_sdk  # noqa: F401
    import lite_aicli.drivers.claude  # noqa: F401
