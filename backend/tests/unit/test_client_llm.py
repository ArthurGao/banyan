"""Which signed-in CLI answers (design §14, C5): models per CLI, the stored choice, the roles."""

import json
import tomllib
from pathlib import Path

import pytest

from banyan.client import llm
from banyan.client.aicli import write_config
from banyan.client.home import MODELS_FILE, prepare
from banyan.llm.roles import Role
from banyan.services.llm_choice import Cli


def test_without_a_models_file_the_template_is_used_and_nothing_is_written(
    tmp_path: Path,
) -> None:
    models = llm.load_models(tmp_path)  # `home.prepare` writes the file, not the reader

    assert models == {
        "claude": llm.Pair("claude-sonnet-5-5", "claude-haiku-5-5"),
        "codex": llm.Pair("gpt-5.6-terra", "gpt-6-luna"),
        "gemini": llm.Pair("gemini-4-hydrogen-high", "gemini-4-hydrogen-low"),
    }
    assert not (tmp_path / MODELS_FILE).exists()


def test_a_hand_edited_model_is_used_and_the_file_is_never_rewritten(tmp_path: Path) -> None:
    prepare(tmp_path)
    path = tmp_path / MODELS_FILE
    path.write_text(path.read_text().replace("gpt-6-luna", "gpt-5.6-luna"))
    edited = path.read_text()

    models = llm.load_models(tmp_path)

    assert models["codex"] == llm.Pair("gpt-5.6-terra", "gpt-5.6-luna")
    assert path.read_text() == edited


@pytest.mark.parametrize(
    "text",
    ["claude: [1, 2]\n", "codex: {strong: 'a b', cheap: x}\n", "- not a mapping\n", "{{{"],
)
def test_a_bad_models_file_is_an_error_naming_it(tmp_path: Path, text: str) -> None:
    (tmp_path / MODELS_FILE).write_text(text)

    with pytest.raises(llm.ModelsError, match=MODELS_FILE):
        llm.load_models(tmp_path)


def test_a_cli_left_out_of_the_models_file_keeps_its_defaults(tmp_path: Path) -> None:
    (tmp_path / MODELS_FILE).write_text("claude: {strong: s1, cheap: c1}\n")

    models = llm.load_models(tmp_path)

    assert models["claude"] == llm.Pair("s1", "c1")
    assert models["gemini"] == llm.Pair("gemini-4-hydrogen-high", "gemini-4-hydrogen-low")


def test_no_choice_yet_is_claude(tmp_path: Path) -> None:
    assert llm.read_choice(tmp_path) == llm.Choice("claude", None)


@pytest.mark.parametrize("text", ["", "{", '{"cli": "deepseek"}', "[]", '{"cli": 3}'])
def test_an_unreadable_choice_is_claude(tmp_path: Path, text: str) -> None:
    (tmp_path / llm.CHOICE_FILE).write_text(text)

    assert llm.read_choice(tmp_path).cli == "claude"


def test_a_choice_is_written_and_read_back(tmp_path: Path) -> None:
    llm.write_choice(tmp_path, llm.Choice("gemini", "2026-12-01"))

    assert llm.read_choice(tmp_path) == llm.Choice("gemini", "2026-12-01")
    assert json.loads((tmp_path / llm.CHOICE_FILE).read_text()) == {
        "cli": "gemini", "gemini_warning_accepted": "2026-12-01",
        "gemini_warning": "antigravity-terms"}  # fmt: skip


def test_an_acceptance_of_the_older_gemini_warning_must_be_given_again(tmp_path: Path) -> None:
    # 0.2.x warned about Gemini CLI and the Google account; Gemini now runs through Antigravity
    # CLI, whose terms differ (access suspended), so the learner is asked again.
    (tmp_path / llm.CHOICE_FILE).write_text(
        '{"cli": "gemini", "gemini_warning_accepted": "2026-12-01"}'
    )

    assert llm.read_choice(tmp_path) == llm.Choice("claude", None)


@pytest.mark.parametrize("cli", ["claude", "codex", "gemini"])
def test_the_strong_model_writes_and_answers_the_cheap_one_does_the_rest(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, cli: Cli
) -> None:
    monkeypatch.setenv("BANYAN_AICLI_BASE_URL", "http://127.0.0.1:1/_aicli/v1")
    monkeypatch.setenv("BANYAN_AICLI_TOKEN", "t")
    pair = llm.load_models(tmp_path)[cli]

    roles = llm.roles_for(llm.load_models(tmp_path), cli)

    for role in Role:
        expected = pair.strong if role in llm.STRONG_ROLES else pair.cheap
        assert roles.roles[role] == f"aicli/{expected}", role
    assert {
        Role.OUTLINE_GENERATE, Role.NODE_EXPLAIN, Role.ANSWER_COMPOSE, Role.IMPORT_GROUP
    } == llm.STRONG_ROLES  # fmt: skip
    assert roles.roles[Role.IMPORT_SEGMENT] == f"aicli/{pair.cheap}"
    assert roles.providers["aicli"].base_url_env == "BANYAN_AICLI_BASE_URL"


def test_lite_aicli_serves_each_cli_with_its_two_models(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"

    write_config(path, llm.load_models(tmp_path))

    config = tomllib.loads(path.read_text())
    assert {name: (up["driver"], up["models"]) for name, up in config["upstreams"].items()} == {
        "claude": ("claude", ["claude-sonnet-5-5", "claude-haiku-5-5"]),
        "codex": ("codex", ["gpt-5.6-terra", "gpt-6-luna"]),
        "gemini": ("gemini", ["gemini-4-hydrogen-high", "gemini-4-hydrogen-low"]),
    }


def test_gemini_chosen_by_hand_without_the_warning_reads_as_claude(tmp_path: Path) -> None:
    # The warning is asked on the settings page; editing llm.json must not get past it.
    (tmp_path / llm.CHOICE_FILE).write_text('{"cli": "gemini", "gemini_warning_accepted": null}')

    assert llm.read_choice(tmp_path) == llm.Choice("claude", None)
