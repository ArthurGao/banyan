"""Settings from the environment (prefix BANYAN_).

Secrets come only from here (AGENTS.md rule 10).
"""

from pathlib import Path
from typing import Any, Literal, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DB_SCHEMA = "banyan"
TEST_SCHEMA_SUFFIX = "_test"
# lite-aicli's account names (its `protocol.ACCOUNT`; config does not import it, a test compares).
AICLI_ACCOUNT = r"[a-z0-9][a-z0-9_-]{0,62}"
MIN_FACADE_KEY = 32  # characters, as lite-aicli asks of LITEAICLI_FACADE_KEY
# Where the client edition serves lite-aicli's local entrance (banyan.client.aicli, banyan.main).
LOCAL_AICLI = "/_aicli"

ONE_PROCESS = (
    "the lite-aicli hub resumes paused jobs in the process that runs the worker: with "
    "BANYAN_AICLI_TOKENS_FILE set, run the worker inside `banyan serve` (BANYAN_RUN_WORKER=true), "
    "not as `banyan worker`"
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="BANYAN_", env_file=".env", extra="ignore")

    # The server edition (deployed, steward) or the client edition (on the learner's computer:
    # SQLite, the local knowledge folder, one process; design §14, set up by `banyan start`).
    edition: Literal["server", "client"] = "server"
    # Required on purpose: a default would point a forgotten environment at some database.
    database_url: str
    db_schema: str = Field(default=DEFAULT_DB_SCHEMA, pattern=r"^[a-z_][a-z0-9_]{0,62}$")

    # The single user's API token (design §9): every /v1 request carries it as a Bearer token.
    api_token: SecretStr = Field(min_length=16)
    # The constant user passed to steward (AGENTS.md rule 11).
    user_id: str = Field(default="owner", min_length=1, max_length=200)

    # LLM roles (design §7): the YAML that maps roles to models. Required unless `fakes` is on.
    roles_file: Path | None = None
    role_timeout_s: float = Field(default=60.0, gt=0)
    # Development and frontend e2e only: every role answers from FakeLLM, steward is FakeSteward.
    fakes: bool = False
    fake_delay_s: float = Field(default=0.0, ge=0, le=5)  # between fake stream chunks
    # Branch history sent with a question, in estimated tokens (design §6.5).
    history_budget: int = Field(default=2000, gt=0)
    # A KB hit: `judge.sufficiency` says sufficient with at least this coverage (design §6.5).
    judge_threshold: float = Field(default=0.7, ge=0, le=1)
    judge_threshold_explain: float = Field(default=0.85, ge=0, le=1)
    # A question branch goes to steward as an episode when closed or after this many new turns
    # (design §8.5).
    episode_every: int = Field(default=5, ge=1)
    # Production: the built frontend (`pnpm build` output), served by this process (design §11).
    frontend_dist: Path | None = None
    # Quick ask (design §5.3): below this confidence the learner is offered a new node.
    classify_threshold: float = Field(default=0.6, ge=0, le=1)
    # How many levels the outline may have (design §4); generated outlines stay at three.
    outline_max_levels: int = Field(default=3, ge=3, le=4)
    # Document import (design §5.6): the largest file, and the most sections it may make nodes of.
    import_max_bytes: int = Field(default=5_242_880, gt=0)
    import_max_nodes: int = Field(default=200, gt=0)
    # Chat import (design §15): off until its stages are done; the upload itself, and the total of
    # the `conversations*.json` it holds once decompressed (a zip bomb stops there).
    chat_import_enabled: bool = False
    chat_import_max_upload_bytes: int = Field(default=2 * 2**30, gt=0)
    chat_import_max_bytes: int = Field(default=200 * 2**20, gt=0)
    # I2: segments per import.group call, and segment jobs at a time (design §15).
    chat_import_group_batch: int = Field(default=150, ge=10)
    chat_import_concurrency: int = Field(default=2, ge=1)
    # Retrieval (design §6.2 step 3, §6.5): items kept and their estimated tokens.
    retrieve_top_k: int = Field(default=8, ge=1, le=50)
    context_budget: int = Field(default=3000, gt=0)

    # Jobs and the worker (design §4, §5.1.1).
    run_worker: bool = (
        True  # `banyan serve` also runs the worker; false when `banyan worker` runs it
    )
    worker_slots: int = Field(default=4, ge=1, le=32)
    job_lease_s: float = Field(default=300.0, gt=0)
    job_max_attempts: int = Field(default=6, ge=1)
    bulk_concurrency: int = Field(default=2, ge=1)
    bulk_max_tokens: int = Field(default=500_000, gt=0)
    explain_tokens_estimate: int = Field(default=20_000, gt=0)
    # A `streaming` answer older than this belongs to a process that died; it becomes `failed`.
    stream_stale_s: float = Field(default=600.0, gt=0)
    # A database that scales to zero (Neon, deploy/oracle): the in-process worker stops querying
    # this long after the last request or job and sleeps until a request or the next due job.
    # Unset: it polls every second, as on a local database.
    worker_idle_after_s: float | None = Field(default=None, gt=0)
    # Connecting may wake a suspended database (a few seconds); the health check waits this long.
    db_connect_timeout_s: float = Field(default=5.0, gt=0)
    # Origins allowed to call the API from a browser (the frontend on another host, e.g. Vercel).
    # Empty: same origin only, the built frontend served by this process (design §11).
    cors_origins: list[str] = []

    # llm-steward (design §8.1): all three or none. Unset URL means steward is not configured and
    # /health says so. The API key has scopes read+write; the review key (scope review) is used
    # only to create collections and deprecate entries, because a review key's writes go live
    # `verified`.
    steward_url: str | None = None
    steward_api_key: SecretStr | None = None
    steward_review_key: SecretStr | None = None
    steward_timeout_s: float = Field(default=10.0, gt=0)
    # The client edition's knowledge base (design §14): a folder of Markdown files used instead of
    # steward. The editions do not mix, so it cannot be set together with steward_url.
    knowledge_dir: Path | None = None
    # Where steward puts KB cards the learner accepts (its `kb.suggest_collection`, design §8.5).
    steward_inbox: str = Field(default="inbox", min_length=1, max_length=200)

    # The web (design §7.3, §6.5). No provider: no web tools; a time-sensitive answer is marked
    # `stale_risk`. Tavily is the default provider (owner decision 2026-11-12).
    search_provider: Literal["tavily"] | None = None
    search_api_key: SecretStr | None = None
    search_max_results: int = Field(default=5, ge=1, le=20)
    fetch_max_tokens: int = Field(default=4000, gt=0)  # one fetched page, after extraction
    fetch_max_bytes: int = Field(default=2_000_000, gt=0)  # one response body, before extraction
    allow_private_urls: bool = False  # local tests only: lifts the outbound guard's address rule
    web_valid_days: int = Field(default=90, gt=0)  # web-derived KB entries expire (design §8.2)
    # The answer loop (answer.compose / node.explain with tools, design §6.2 step 5).
    answer_max_steps: int = Field(default=6, ge=1, le=20)  # model requests in one answer
    answer_max_tokens: int = Field(default=2000, gt=0)  # answer.compose output
    answer_timeout_s: float = Field(default=180.0, gt=0)  # the whole loop, searches included
    # The whole loop's tokens, input and output of every request (AGENTS.md rule 3: a hard
    # token budget). Each request re-sends what came before, fetched pages included.
    answer_loop_tokens: int = Field(default=100_000, gt=0)

    # The lite-aicli hub (design §7.1, provider `aicli`): roles on the owner's subscription through
    # `liteaicli connect` on their computer. Both or neither; mounted at /aicli when set. One
    # account: Banyan v1 has one user (AGENTS.md rule 11). The facade key is the provider's API key
    # in the roles file too, hence its own variable, without the BANYAN_ prefix.
    aicli_tokens_file: Path | None = None
    aicli_account: str | None = Field(default=None, pattern=rf"^{AICLI_ACCOUNT}$")
    aicli_facade_key: SecretStr | None = Field(
        default=None, validation_alias="LITEAICLI_FACADE_KEY"
    )

    @field_validator("db_schema")
    @classmethod
    def _not_a_test_schema(cls, value: str) -> str:
        # Tests drop `*_test` schemas with CASCADE; the app must never live in one.
        if value.endswith(TEST_SCHEMA_SUFFIX):
            raise ValueError(
                f"schema {value!r} is reserved for tests (ends with {TEST_SCHEMA_SUFFIX!r})"
            )
        return value

    @field_validator(
        "steward_url", "steward_api_key", "steward_review_key", "search_provider",
        "search_api_key", "aicli_tokens_file", "aicli_account", "aicli_facade_key", mode="before",
    )  # fmt: skip
    @classmethod
    def _blank_is_unset(cls, value: Any) -> Any:
        # `BANYAN_STEWARD_URL=` in a .env file arrives as "", not as an absent variable.
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("steward_url")
    @classmethod
    def _http_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname or " " in value:
            raise ValueError("steward_url must be an http(s) URL with a host")
        return value

    @model_validator(mode="after")
    def _steward_complete(self) -> Self:
        # A partial group would only fail at the first request (401/403); fail at startup instead.
        if self.steward_url is not None and (
            self.steward_api_key is None or self.steward_review_key is None
        ):
            raise ValueError(
                "steward_url is set: steward_api_key and steward_review_key are required too"
            )
        return self

    @model_validator(mode="after")
    def _client_edition(self) -> Self:
        if self.edition != "client":
            return self
        if not self.database_url.startswith("sqlite"):
            raise ValueError("the client edition keeps its data in SQLite: database_url")
        if self.knowledge_dir is None:
            raise ValueError("the client edition needs its knowledge folder: knowledge_dir")
        if not self.run_worker:
            raise ValueError("the client edition is one process (SQLite): run_worker must be on")
        return self

    @model_validator(mode="after")
    def _one_knowledge_backend(self) -> Self:
        if self.knowledge_dir is not None and self.steward_url is not None:
            raise ValueError("knowledge_dir and steward_url are both set: use one or the other")
        return self

    @model_validator(mode="after")
    def _search_complete(self) -> Self:
        if self.search_provider is not None and self.search_api_key is None:
            raise ValueError("search_provider is set: search_api_key is required too")
        return self

    @model_validator(mode="after")
    def _aicli_complete(self) -> Self:
        if (self.aicli_tokens_file is None) != (self.aicli_account is None):
            given, missing = (
                ("aicli_tokens_file", "aicli_account")
                if self.aicli_account is None
                else ("aicli_account", "aicli_tokens_file")
            )
            raise ValueError(f"{given} is set: {missing} is required too (the lite-aicli hub)")
        if self.aicli_tokens_file is not None:
            key = self.aicli_facade_key.get_secret_value() if self.aicli_facade_key else ""
            if len(key) < MIN_FACADE_KEY:
                raise ValueError(
                    "the lite-aicli hub is configured: LITEAICLI_FACADE_KEY must be set, "
                    f"at least {MIN_FACADE_KEY} characters"
                )
            if not self.run_worker:
                raise ValueError(ONE_PROCESS)
        return self
