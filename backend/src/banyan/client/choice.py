"""The settings page's model choice in the client edition (design §14, C5): which signed-in CLI
answers, read from lite-aicli's own checks, switched for every role at once.

Readiness is lite-aicli's `doctor` per upstream (one upstream per CLI, named after its driver):
a CLI with a failed check, or a sign-in that would bill per token, is not ready and cannot be
chosen. Gemini asks once for Google's risk (its terms forbid this use; accounts were suspended).
"""

import asyncio
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from banyan.client import llm
from banyan.errors import CliNotReady, GeminiWarningNotAccepted
from banyan.llm import RoleClient
from banyan.services.llm_choice import CLIS, Cli, CliOption, LlmChoiceView

GEMINI_WARNING = (
    "Google's terms say that using Gemini CLI's sign-in from other software is a violation, and "
    "Google has suspended accounts for it. Choose Gemini only if you accept that your Google "
    "account may be suspended."
)
Run = Callable[..., list[Any]]


@dataclass
class Readiness:
    fails: list[str] = field(default_factory=list)  # what keeps the CLI from answering
    warns: list[str] = field(default_factory=list)  # only worth saying


@dataclass
class Checks:
    per_cli: dict[Cli, Readiness]
    general: list[str]  # lite-aicli's own setup (caps, file modes, the environment): notes


def read_checks(config: Path, state_dir: Path, run: Run | None = None) -> Checks:
    """lite-aicli's `doctor`: each check of a CLI's upstream (named `<cli>: ...`) goes to that CLI,
    the rest are notes. A failed check, or a login that would bill per token, keeps a CLI from
    answering; the risk notice is asked about at start, so it is left out."""
    if run is None:
        from lite_aicli.doctor import run_checks

        run = run_checks
    # The checks run the CLIs: they need nothing of Banyan's, least of all the entrance's token.
    environ = {k: v for k, v in os.environ.items() if k not in llm.AICLI_ENV}
    found = Checks({cli: Readiness() for cli in CLIS}, [])
    for check in run(config, environ=environ, state_dir=state_dir):
        if check.status == "ok" or check.name == "risk notice":
            continue
        name, _, what = check.name.partition(": ")
        if name not in found.per_cli:
            found.general.append(f"{check.name}: {check.detail}")
            if check.status == "fail":  # lite-aicli itself cannot run (its config): no CLI can
                for ready in found.per_cli.values():
                    ready.fails.append(f"{check.name}: {check.detail}")
            continue
        ready = found.per_cli[name]
        refused = check.status == "fail" or what.endswith(" login")  # billing: the driver refuses
        (ready.fails if refused else ready.warns).append(check.detail)
    return found


class LocalLlmChoice:
    """`LlmChooser` of the client edition: the choice lives in the data folder's `llm.json`."""

    def __init__(
        self,
        home: Path,
        models: Mapping[Cli, llm.Pair],
        config: Path,
        state_dir: Path,
        client: RoleClient,
        *,
        timeout_s: float,
        run: Run | None = None,
        today: Callable[[], date] = date.today,
    ) -> None:
        self._home = home
        self._models = dict(models)
        self._config = config
        self._state = state_dir
        self._client = client
        self._timeout_s = timeout_s
        self._run = run
        self._today = today
        self._lock = asyncio.Lock()  # one switch at a time

    async def view(self) -> LlmChoiceView:
        async with self._lock:  # readiness and choice from the same moment, not mid-switch
            return self._view(await self._read())

    async def choose(self, cli: Cli, *, accept_gemini_warning: bool) -> LlmChoiceView:
        async with self._lock:
            current = llm.read_choice(self._home)
            accepted = current.gemini_warning_accepted
            if cli == "gemini" and accepted is None:
                if not accept_gemini_warning:
                    raise GeminiWarningNotAccepted(GEMINI_WARNING)
                accepted = self._today().isoformat()
            found = await self._read()
            fails = found[cli].fails
            if fails:
                raise CliNotReady(f"{llm.LABELS[cli]} is not ready: " + "; ".join(fails))
            roles = llm.roles_for(self._models, cli)
            replacement = RoleClient.from_config(roles, timeout_s=self._timeout_s)
            llm.write_choice(self._home, llm.Choice(cli, accepted))
            self._client.replace_with(replacement)
            return self._view(found)

    async def _read(self) -> dict[Cli, Readiness]:
        checks = await asyncio.to_thread(read_checks, self._config, self._state, self._run)
        return checks.per_cli

    def _view(self, found: Mapping[Cli, Readiness]) -> LlmChoiceView:
        choice = llm.read_choice(self._home)
        options = tuple(
            CliOption(
                id=cli,
                label=llm.LABELS[cli],
                strong_model=self._models[cli].strong,
                cheap_model=self._models[cli].cheap,
                ready=not found[cli].fails,
                problems=tuple(found[cli].fails),
                warning=GEMINI_WARNING if cli == "gemini" else None,
            )
            for cli in CLIS
        )
        accepted = choice.gemini_warning_accepted is not None
        return LlmChoiceView(chosen=choice.cli, gemini_warning_accepted=accepted, options=options)
