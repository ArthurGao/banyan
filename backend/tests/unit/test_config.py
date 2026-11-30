from pathlib import Path

import pytest
from pydantic import ValidationError

from banyan.config import Settings

URL = "postgresql+asyncpg://u:p@localhost:5432/banyan"
TOKEN = "a-token-of-16-chars"

pytestmark = pytest.mark.usefixtures("no_env")


def test_database_url_is_required() -> None:
    with pytest.raises(ValidationError, match="database_url"):
        Settings(_env_file=None, api_token=TOKEN)


def test_defaults_to_the_banyan_schema_and_no_steward() -> None:
    settings = Settings(_env_file=None, database_url=URL, api_token=TOKEN)
    assert settings.db_schema == "banyan"
    assert settings.steward_url is None


@pytest.mark.parametrize("schema", ["banyan_test", "anything_test"])
def test_a_test_schema_is_refused(schema: str) -> None:
    with pytest.raises(ValidationError, match="reserved for tests"):
        Settings(_env_file=None, database_url=URL, api_token=TOKEN, db_schema=schema)


@pytest.mark.parametrize("schema", ["Banyan", "1banyan", "ban-yan", "a; drop schema x"])
def test_a_schema_name_must_be_a_plain_identifier(schema: str) -> None:
    with pytest.raises(ValidationError, match="db_schema"):
        Settings(_env_file=None, database_url=URL, api_token=TOKEN, db_schema=schema)


@pytest.mark.parametrize(
    "keys",
    [{}, {"steward_api_key": "k"}, {"steward_review_key": "r"}],
)
def test_a_partial_steward_group_fails_at_startup(keys: dict[str, str]) -> None:
    with pytest.raises(ValidationError, match="steward_api_key and steward_review_key"):
        Settings(_env_file=None, database_url=URL, api_token=TOKEN, steward_url="http://s", **keys)  # type: ignore[arg-type]


def test_a_complete_steward_group_is_accepted() -> None:
    settings = Settings(
        _env_file=None,
        database_url=URL,
        api_token=TOKEN,
        steward_url="http://s",
        steward_api_key="k",
        steward_review_key="r",
    )
    assert settings.steward_review_key is not None
    assert settings.steward_review_key.get_secret_value() == "r"


@pytest.mark.parametrize("blank", ["", "  "])
def test_a_blank_steward_url_means_not_configured(blank: str) -> None:
    # `BANYAN_STEWARD_URL=` in a .env file is an empty string, not an absent variable.
    settings = Settings(_env_file=None, database_url=URL, api_token=TOKEN, steward_url=blank)
    assert settings.steward_url is None


def test_blank_steward_keys_count_as_missing() -> None:
    with pytest.raises(ValidationError, match="steward_api_key and steward_review_key"):
        Settings(
            _env_file=None,
            database_url=URL,
            api_token=TOKEN,
            steward_url="http://s",
            steward_api_key="",
            steward_review_key=" ",
        )


@pytest.mark.parametrize(
    "url", ["127.0.0.1:8600", "ftp://steward", "http://", "http://?x", "http://bad host"]
)
def test_the_steward_url_must_be_http_with_a_host(url: str) -> None:
    with pytest.raises(ValidationError, match="steward_url"):
        Settings(
            _env_file=None,
            database_url=URL,
            api_token=TOKEN,
            steward_url=url,
            steward_api_key="k",
            steward_review_key="r",
        )


def test_the_api_token_is_required_and_not_trivially_short() -> None:
    with pytest.raises(ValidationError, match="api_token"):
        Settings(_env_file=None, database_url=URL)
    with pytest.raises(ValidationError, match="api_token"):
        Settings(_env_file=None, database_url=URL, api_token="short")


def test_a_search_provider_without_its_key_fails_at_startup() -> None:
    with pytest.raises(ValidationError, match="search_api_key is required"):
        Settings(_env_file=None, database_url=URL, api_token=TOKEN, search_provider="tavily")
    blank = Settings(_env_file=None, database_url=URL, api_token=TOKEN, search_provider="")
    assert blank.search_provider is None  # `BANYAN_SEARCH_PROVIDER=` in .env is unset


# The lite-aicli hub (design §7.1, provider `aicli`): tokens file and account together, with the
# facade key from LITEAICLI_FACADE_KEY (no BANYAN_ prefix: the roles file names the same variable).
FACADE_KEY = "f" * 32


def aicli(
    monkeypatch: pytest.MonkeyPatch, key: str | None = FACADE_KEY, **fields: object
) -> Settings:
    if key is not None:
        monkeypatch.setenv("LITEAICLI_FACADE_KEY", key)
    return Settings(_env_file=None, database_url=URL, api_token=TOKEN, **fields)  # type: ignore[arg-type]


def test_the_hub_is_off_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = aicli(monkeypatch, key=None)
    assert (settings.aicli_tokens_file, settings.aicli_account, settings.aicli_facade_key) == (
        None, None, None,
    )  # fmt: skip


def test_the_hub_takes_its_tokens_file_account_and_key(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = aicli(monkeypatch, aicli_tokens_file="/srv/hub-tokens.json", aicli_account="owner")
    assert (str(settings.aicli_tokens_file), settings.aicli_account) == (
        "/srv/hub-tokens.json", "owner",
    )  # fmt: skip
    assert settings.aicli_facade_key is not None
    assert settings.aicli_facade_key.get_secret_value() == FACADE_KEY


@pytest.mark.parametrize(
    ("fields", "key", "problem"),
    [
        ({"aicli_tokens_file": "/srv/t.json"}, FACADE_KEY, "aicli_account is required"),
        ({"aicli_account": "owner"}, FACADE_KEY, "aicli_tokens_file is required"),
        ({"aicli_tokens_file": "/srv/t.json", "aicli_account": "owner"}, None,
         "LITEAICLI_FACADE_KEY"),
        ({"aicli_tokens_file": "/srv/t.json", "aicli_account": "owner"}, "short",
         "at least 32"),
        ({"aicli_tokens_file": "/srv/t.json", "aicli_account": "Owner!"}, FACADE_KEY,
         "aicli_account\n  String should match pattern"),
    ],
)  # fmt: skip
def test_a_half_configured_hub_fails_at_startup(
    monkeypatch: pytest.MonkeyPatch, fields: dict[str, str], key: str | None, problem: str
) -> None:
    monkeypatch.delenv("LITEAICLI_FACADE_KEY", raising=False)
    with pytest.raises(ValidationError, match=problem):
        aicli(monkeypatch, key=key, **fields)


def test_the_account_rule_is_lite_aiclis() -> None:
    from lite_aicli.protocol import ACCOUNT

    from banyan.config import AICLI_ACCOUNT

    assert AICLI_ACCOUNT == ACCOUNT.pattern


ONE_PROCESS = "the lite-aicli hub resumes paused jobs in the process that runs the worker"


def test_the_hub_needs_the_worker_in_its_process(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match=ONE_PROCESS):
        aicli(monkeypatch, aicli_tokens_file="/srv/t.json", aicli_account="owner", run_worker=False)
    assert aicli(monkeypatch, run_worker=False).run_worker is False  # without the hub: allowed


def test_banyan_worker_refuses_to_run_apart_from_the_hub(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from typer.testing import CliRunner

    from banyan.cli import app

    monkeypatch.chdir(tmp_path)  # no .env here
    for name, value in {
        "BANYAN_DATABASE_URL": URL, "BANYAN_API_TOKEN": TOKEN, "LITEAICLI_FACADE_KEY": FACADE_KEY,
        "BANYAN_AICLI_TOKENS_FILE": str(tmp_path / "t.json"), "BANYAN_AICLI_ACCOUNT": "owner",
    }.items():  # fmt: skip
        monkeypatch.setenv(name, value)
    result = CliRunner().invoke(app, ["worker"])
    assert result.exit_code == 2
    assert ONE_PROCESS in result.output
