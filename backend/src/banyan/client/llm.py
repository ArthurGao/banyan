"""Which signed-in AI CLI answers in the client edition (design §14, C5): Claude (Claude Code),
ChatGPT (Codex) or Gemini (Antigravity CLI), one choice for every role.

`models.yaml` in the data folder names each CLI's strong and cheap model (copied from this package
once, edited by hand, never rewritten); `llm.json` holds the learner's choice (written by Banyan).
The roles are built from the two: the strong model writes outlines, explanations and answers, the
cheap one does the rest. Every model is reached through lite-aicli's local entrance (provider
`aicli`).
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from banyan.client.home import MODELS_FILE, models_template, write_private
from banyan.llm.config import ModelConfig, ProviderConfig, RolesConfig
from banyan.llm.roles import Role
from banyan.services.llm_choice import CLIS, Cli

# The entrance `banyan start` serves (its address and token), read by the `aicli` provider.
AICLI_BASE_URL_ENV, AICLI_TOKEN_ENV = "BANYAN_AICLI_BASE_URL", "BANYAN_AICLI_TOKEN"
AICLI_ENV = (AICLI_BASE_URL_ENV, AICLI_TOKEN_ENV)
LABELS: dict[Cli, str] = {"claude": "Claude", "codex": "ChatGPT (Codex)", "gemini": "Gemini"}
# Each CLI's timeout multiplier for every role (`RoleClient` timeouts). Gemini through Antigravity
# CLI: 3 of 11 calls passed the 60 s role timeout and the answer loop took 156 s of its 180 s
# (measured 2026-12-02); Claude Code and Codex finish within the defaults.
TIMEOUT_SCALE: dict[Cli, float] = {"claude": 1.0, "codex": 1.0, "gemini": 3.0}
CHOICE_FILE = "llm.json"
PROVIDER = "aicli"
STRONG_ROLES = frozenset(
    {Role.OUTLINE_GENERATE, Role.NODE_EXPLAIN, Role.ANSWER_COMPOSE, Role.IMPORT_GROUP}
)
CONTEXT = 200_000  # what Banyan assumes of every CLI's models (prompt budgets stay far below)
# A model name reaches a CLI's command line (lite-aicli passes only these characters too).
_MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,99}")


class ModelsError(ValueError):
    """`models.yaml` cannot be used; the message names the file and what is wrong."""


@dataclass(frozen=True)
class Pair:
    strong: str
    cheap: str

    def names(self) -> tuple[str, ...]:
        """The pair's models, once each (both may be the same model)."""
        return tuple(dict.fromkeys((self.strong, self.cheap)))


@dataclass(frozen=True)
class Choice:
    cli: Cli
    gemini_warning_accepted: str | None  # the date the learner accepted GEMINI_WARNING_ID's risk


# Shown before Gemini is chosen, and which warning an acceptance was for: a new text gets a new id,
# so the learner is asked again. 0.2.x warned about Gemini CLI and the Google account (stored
# without an id); Gemini now runs through Antigravity CLI, whose terms differ.
GEMINI_WARNING = (
    "Gemini runs through Antigravity CLI, whose terms forbid using it as a model backend for "
    "other software, which is what Banyan does; your Antigravity access may be suspended for it "
    "(your Google account is not affected). Choose Gemini only if you accept that."
)
GEMINI_WARNING_ID = "antigravity-terms"


def load_models(home: Path) -> dict[Cli, Pair]:
    """Each CLI's two models: the template's, overridden by the data folder's `models.yaml`
    (written by `home.prepare` on the first start; a missing file means the template's)."""
    defaults = _parse(yaml.safe_load(models_template()), MODELS_FILE)
    path = home / MODELS_FILE
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return defaults
    except (OSError, yaml.YAMLError) as exc:
        raise ModelsError(f"{path} cannot be read: {type(exc).__name__}") from None
    return {**defaults, **_parse(raw, str(path))}


def _parse(raw: Any, where: str) -> dict[Cli, Pair]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ModelsError(f"{where}: expected one entry per CLI ({', '.join(CLIS)})")
    pairs: dict[Cli, Pair] = {}
    for cli in CLIS:
        entry = raw.get(cli)
        if entry is None:
            continue
        if not isinstance(entry, dict) or not all(
            isinstance(entry.get(k), str) and _MODEL_NAME.fullmatch(entry[k])
            for k in ("strong", "cheap")
        ):
            raise ModelsError(f"{where}: {cli} needs a model name for strong and for cheap")
        pairs[cli] = Pair(entry["strong"], entry["cheap"])
    return pairs


def read_choice(home: Path) -> Choice:
    """The stored choice; a missing or unreadable file is Claude."""
    try:
        raw = json.loads((home / CHOICE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raw = None
    if not isinstance(raw, dict) or raw.get("cli") not in CLIS:
        return Choice("claude", None)
    accepted = raw.get("gemini_warning_accepted")
    current = raw.get("gemini_warning") == GEMINI_WARNING_ID
    accepted = accepted if isinstance(accepted, str) and current else None
    if raw["cli"] == "gemini" and accepted is None:  # chosen by hand: the warning was not seen
        return Choice("claude", None)
    return Choice(raw["cli"], accepted)


def write_choice(home: Path, choice: Choice) -> None:
    body: dict[str, str | None] = {
        "cli": choice.cli,
        "gemini_warning_accepted": choice.gemini_warning_accepted,
    }
    if choice.gemini_warning_accepted is not None:
        body["gemini_warning"] = GEMINI_WARNING_ID
    write_private(home / CHOICE_FILE, json.dumps(body) + "\n")


def roles_for(models: Mapping[Cli, Pair], cli: Cli) -> RolesConfig:
    """Every role on `cli`'s models (strong or cheap); all CLIs' models are registered."""
    registered = [
        ModelConfig(provider=PROVIDER, name=name, tools=True, structured=True, context=CONTEXT)
        for name in dict.fromkeys(n for p in models.values() for n in p.names())
    ]
    pair = models[cli]
    return RolesConfig(
        providers={
            PROVIDER: ProviderConfig(
                kind="openai_compatible",
                base_url_env=AICLI_BASE_URL_ENV,
                api_key_env=AICLI_TOKEN_ENV,
            )
        },
        models=registered,
        roles={
            role: f"{PROVIDER}/{pair.strong if role in STRONG_ROLES else pair.cheap}"
            for role in Role
        },
    )
