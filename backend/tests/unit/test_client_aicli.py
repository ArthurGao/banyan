"""The client edition's roles go through lite-aicli (design §14): the provider's URL comes from the
environment (`banyan start` picks the port), and lite-aicli serves exactly the models models.yaml
names, one upstream per CLI (C5)."""

import os
from pathlib import Path

import pytest
from lite_aicli.upstreams.config import CliUpstreamConfig, load
from pydantic import ValidationError

from banyan.client.aicli import write_config
from banyan.client.llm import load_models
from banyan.llm.config import ProviderConfig


@pytest.fixture(autouse=True)
def _token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BANYAN_AICLI_TOKEN", "set by banyan start")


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


def test_lite_aicli_loads_one_upstream_per_cli_with_its_models(tmp_path: Path) -> None:
    models = load_models(tmp_path)
    path = tmp_path / "aicli" / "config.toml"

    write_config(path, models)

    loaded = {u.name: u for u in load(path).upstreams}  # lite-aicli's own loader accepts it
    assert sorted(loaded) == ["claude", "codex", "gemini"]
    for cli, upstream in loaded.items():
        assert isinstance(upstream, CliUpstreamConfig)
        pair = models[cli]  # type: ignore[index]
        assert (upstream.driver, upstream.models) == (cli, (pair.strong, pair.cheap))
    if os.name != "nt":  # Windows has no POSIX modes; the per-user folder keeps it private
        assert (path.stat().st_mode & 0o777) == 0o600


def test_the_claude_driver_ships_with_banyan() -> None:
    # The client edition runs Claude Code through lite-aicli's claude extra: without it every start
    # stops at "claude extra not installed" (found in the owner's acceptance, 2026-12-01).
    import claude_agent_sdk  # noqa: F401
    import lite_aicli.drivers.claude  # noqa: F401


def test_the_pinned_lite_aicli_runs_gemini_through_antigravity_cli() -> None:
    # Gemini CLI no longer serves personal accounts; lite-aicli 0.3.1's `gemini` driver runs `agy`,
    # which the models in models.yaml and the warning name (design §12, 2026-12-02).
    from lite_aicli.drivers.headless.clis import HEADLESS_CLIS

    assert HEADLESS_CLIS["gemini"].binary == "agy"
