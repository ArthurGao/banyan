# C5 — Choosing the AI CLI on a settings page (client edition)

**Goal:** the learner picks which signed-in CLI answers — Claude (Claude Code), ChatGPT (Codex) or Gemini (Gemini
CLI) — on a settings page; choosing Gemini first shows a warning that Google may suspend the account, in the
app's own dialog, and switches only once the learner confirms.

**Owner decisions (2026-12-01):** one switch on a settings page for all roles (no per-role choice, no per-question
choice); Gemini through its CLI with the warning; client edition only (the server edition keeps its roles file);
English is the UI's default language.

**Spec:** design §14 (client edition), §7 (role layer); lite-aicli A5 (`driver = "codex" | "gemini"`, v0.3.0).

## Global constraints

- Role layer rule 4 stays: call sites name a role; the mapping comes from configuration; a failed call raises; no
  fallback to another CLI when the chosen one fails.
- Only `banyan.client`, `banyan.main` and `banyan.api.aicli` import `lite_aicli` (import-linter contract).
- Tests never run a real CLI (lite-aicli's checks are faked at its `run_checks` boundary).
- UI strings English by default (the i18n catalogue has the Chinese ones); no `window.alert` / `confirm`.

## Design

- `banyan/client/models.yaml` (copied to the data folder once, edited by hand): each CLI's strong and cheap model.
  Defaults, verified against the installed CLIs on 2026-12-01: Claude `claude-sonnet-5-5` / `claude-haiku-5-5`;
  Codex `gpt-5.6-terra` / `gpt-6-luna` (the ChatGPT plan's catalogue); Gemini `gemini-2.5-pro` /
  `gemini-2.5-flash` (Gemini CLI 0.71.1's defaults). Strong roles: `outline.generate`, `node.explain`,
  `answer.compose`; every other role uses the cheap one.
- `llm.json` in the data folder, written by Banyan: `{"cli": "claude" | "codex" | "gemini",
  "gemini_warning_accepted": "<date>" | null}`. Missing: Claude.
- The roles are built in code from the two (`client.llm.roles_for(models, cli)`), on the existing `aicli`
  provider; `roles.yaml` is no longer used by the client edition.
- lite-aicli's `config.toml` gets one upstream per CLI (`claude`, `codex`, `gemini`) with its two models.
- `banyan start`: the checks of the **chosen** CLI only; when it is not ready the start goes on with a note (the
  learner can switch on the page) — a start no longer refuses because one CLI is signed out.
- API (client edition only; 404 in the server edition): `GET /v1/settings/llm` → the chosen CLI, and per CLI its
  label, models and readiness (installed, signed in, with lite-aicli's message); `PUT /v1/settings/llm`
  `{cli, accept_gemini_warning?}` → 409 `gemini_warning_not_accepted` until accepted once, 409 `cli_not_ready` when
  the CLI fails its checks; otherwise persists and swaps the roles in place (`RoleClient.replace_with`), so the next
  call uses the new CLI. `/v1/meta` says whether the choice is offered.
- Frontend: `/settings` page (header link), a radio group with each CLI's status and models; choosing Gemini opens
  the app's dialog with the warning; errors as a toast.

## Tasks

1. `client.llm`: presets, `models.yaml`, `llm.json`, `roles_for`; lite-aicli config with three upstreams.
   Tests: roles per CLI (strong / cheap split), a hand-edited model is used, a corrupt `llm.json` reads as Claude.
2. `banyan start`: chosen CLI's checks only; not ready → note, start goes on. Tests in `test_client_start.py`.
3. `RoleClient.replace_with` + the API (`api/v1/settings_llm.py`, service in `client`), edition guard, OpenAPI.
   Tests: GET shape, PUT switches the provenance of the next call, the Gemini 409 then accept, not-ready 409,
   404 in the server edition.
4. Frontend page, dialog, i18n, tests (Vitest: Gemini asks first; cancel keeps the choice; a not-ready CLI shows
   why and cannot be chosen).
5. lite-aicli v0.3.0 pinned; Windows guard removed (lite-aicli W1); docs/client.md (choosing a model, the Gemini
   warning, installing Codex / Gemini CLI); design §12 C5 and §14.

## Review focus

- Switching while an answer is streaming: the running answer keeps its model; the next one uses the new CLI.
- A CLI uninstalled after it was chosen: the start still comes up; the page shows it not ready.
- Gemini chosen by editing `llm.json` by hand without the warning: the start warns as well.
