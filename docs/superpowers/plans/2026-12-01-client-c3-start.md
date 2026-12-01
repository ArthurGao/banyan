# Client 版 C3（形态与启动）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `banyan start` 在一台没有 Postgres / Ollama / steward 的电脑上，从零开始建好数据目录、检查 Claude Code 登录、起服务（API +
worker + lite-aicli 本地入口），打开浏览器就能学习；前端拿到 token 不用手填，记忆页能手写记忆。

**Architecture:** client 版是一组默认值，不是另一套代码：`BANYAN_EDITION=client` 时 `Settings` 要求 SQLite、本地知识库、单进程；
`banyan start` 首次运行在数据目录写一个 `banyan.env`（随机 token、数据库、知识目录、roles 文件）和一份 roles 模板，之后照常用
`Settings(_env_file=…)` 读。lite-aicli 的本地入口挂在 Banyan 同一个端口的 `/_aicli` 下，roles 的 provider 用 `base_url_env` 指向它，
token 每次启动随机、只在进程内存里。

**Tech Stack:** Python 3.12、platformdirs（新依赖）、lite-aicli `[claude,serve]`、Starlette TrustedHostMiddleware、React + Vitest。

**Spec:** `docs/superpowers/specs/2026-12-01-client-edition-design.md` §4 D3、D5，§5（1–5 条），§7 C3；设计 §14；C2 已完成的本地知识库。

## Global Constraints

- 代码里不出现模型名（规则 4）：client 的模型只在 roles 模板（包内数据文件）与用户数据目录的 `roles.yaml` 里。
- `lite_aicli` 只能被 `banyan.main`、`banyan.api.aicli` 与新的 `banyan.client`（启动器）导入（改 import-linter 契约）。
- 测试不碰真实 Claude（规则 8）：涉及 lite-aicli 的测试用它的 `http` upstream 指向 loopback 上的假 OpenAI 服务（C0 S2 的做法）。
- server 版行为不变：`BANYAN_EDITION` 默认 `server`，现有配置与部署零改动。
- 前端文案中英双语（i18n），沿用现有组件；不用浏览器原生 alert/confirm。
- 提交前要 owner 同意；"提出提交"只是提出。

## 决定（agent 的选择，owner 说按最合适的做）

| 问题 | 选择 | 理由 |
|---|---|---|
| lite-aicli 入口放哪 | 挂在 Banyan 同端口的 `/_aicli`（不是另开端口） | 一个端口、一个 Host 检查；C0 S2 证明了同进程流式可行；token 随机且只在内存 |
| client 版先支持哪些 CLI | C3 只接 Claude Code；Codex / Gemini 在 lite-aicli 补齐 driver 后，只需在 roles 模板加 provider 与模型 | lite-aicli 现在只有 claude driver（`CliUpstreamConfig.driver: Literal["claude"]`） |
| 风险声明 | 首次 `banyan start` 在终端打印 lite-aicli 的 NOTICE，问 `[y/N]`，同意后写入 lite-aicli 的 state 目录 | 与 `liteaicli accept-risk` 同一份文本、同一个记录 |
| busy（429 `liteaicli_busy`） | 任务暂停 30 秒再试、不耗次数；交互请求给 `aicli_busy` 错误码（前端提示稍后重试，保留"重试"按钮） | owner 同意"忙就排队"；交互请求不在服务端排队（用户在等） |
| 已在运行 | 数据目录的 `banyan.lock` 记 pid 与端口；再次 `start` 时若那个进程还活着且 `/health` 有答复，只打开浏览器 | 双击两次不会起两个进程（单进程是 SQLite 上限锁的前提） |
| 端口 | 8800 起试 10 个，都被占则让系统分配 | spec §5 |

## Review Focus

1. **第一次启动时 Claude Code 没装或没登录**：给出该做什么（安装 / `claude` 里 `/login`）并退出码非零，不留下半初始化的状态（再次运行能继续）。→ Task 6。
2. **别的网页想用本机端口**（DNS rebinding、恶意页面请求 `http://127.0.0.1:8800/_aicli/...`）：Host 不对 → 421；没有 aicli token → 401。→ Task 3、Task 5。
3. **token 出现在地址栏**：前端读到后立即从地址栏抹掉（`history.replaceState`），不进浏览历史以外的地方。→ Task 7。
4. **用户手改了 `roles.yaml` 或 `banyan.env`**：`start` 不覆盖已有文件；文件写坏时给出文件名与错误再退出。→ Task 1、Task 6。
5. **进程被强杀后再启动**：过期的 `banyan.lock` 被识别（pid 不在或端口不答复）并覆盖。→ Task 6。

---

### Task 1: client 形态与数据目录

**Files:**
- Modify: `backend/pyproject.toml`（依赖 `platformdirs>=4`）、`backend/src/banyan/config.py`
- Create: `backend/src/banyan/client/__init__.py`、`backend/src/banyan/client/home.py`
- Test: `backend/tests/unit/test_client_home.py`

**Interfaces:**
- `Settings.edition: Literal["server", "client"] = "server"`；`client` 时校验：`database_url` 是 SQLite、`knowledge_dir` 已设、`steward_url` 未设、`run_worker` 为真，否则启动错误
- `banyan.client.home.data_dir() -> Path`：`BANYAN_HOME` 环境变量优先，否则 `platformdirs.user_data_dir("Banyan", appauthor=False)`
- `banyan.client.home.prepare(home: Path) -> Path`：首次时建目录并写 `home/banyan.env`（`BANYAN_EDITION=client`、`BANYAN_DATABASE_URL=sqlite+aiosqlite:///<home>/banyan.db`、`BANYAN_API_TOKEN=<secrets.token_urlsafe(32)>`、`BANYAN_KNOWLEDGE_DIR=<home>/knowledge`、`BANYAN_ROLES_FILE=<home>/roles.yaml`，文件 mode 600）与 `home/roles.yaml`（从包内模板复制）；已存在的文件一律不动；返回 env 文件路径
- 知识目录默认放数据目录下（spec 草稿写 `~/Banyan/knowledge`；放数据目录便于整体备份，用户可在 `banyan.env` 改；ruling）

- [ ] **Step 1: 失败的测试**

```python
def test_prepare_writes_a_client_env_once(tmp_path):
    env = prepare(tmp_path)
    first = env.read_text()
    assert "BANYAN_EDITION=client" in first and "sqlite+aiosqlite:///" in first
    assert stat.S_IMODE(env.stat().st_mode) == 0o600
    (tmp_path / "roles.yaml").write_text("edited by hand")
    prepare(tmp_path)
    assert env.read_text() == first and (tmp_path / "roles.yaml").read_text() == "edited by hand"

def test_client_settings_refuse_postgres_and_steward(tmp_path): ...   # ValidationError naming the field
def test_client_settings_from_the_prepared_env(tmp_path):
    settings = Settings(_env_file=prepare(tmp_path))
    assert (settings.edition, settings.knowledge_dir) == ("client", tmp_path / "knowledge")
def test_banyan_home_overrides_the_data_dir(monkeypatch, tmp_path): ...
```

- [ ] **Step 2–4:** 红 → 实现 → 绿；`uv run --no-sync mypy && uv run --no-sync lint-imports`
- [ ] **Step 5: 提出提交** `feat(client): the client edition's settings and data directory`

### Task 2: roles 指向 lite-aicli，模型只在配置里

**Files:**
- Modify: `backend/src/banyan/llm/config.py`（`ProviderConfig.base_url_env: str | None`，与 `base_url` 二选一）、`backend/src/banyan/llm/client.py`（解析时读环境变量）
- Create: `backend/src/banyan/client/roles.yaml`（包内模板：provider `aicli: {kind: openai_compatible, base_url_env: BANYAN_AICLI_BASE_URL, api_key_env: BANYAN_AICLI_TOKEN}`，模型 `claude-sonnet-5-5`（强）与 `claude-haiku-5-5`（便宜）及能力表，全部 role 映射）、`backend/src/banyan/client/aicli.py`
- Test: `backend/tests/unit/test_client_aicli.py`、`backend/tests/unit/test_roles_config.py`（追加）

**Interfaces:**
- `banyan.client.aicli.cli_models(roles: RolesConfig, provider: str = "aicli") -> tuple[str, ...]`：roles 里该 provider 的全部模型名
- `banyan.client.aicli.write_config(path: Path, models: tuple[str, ...]) -> None`：写 lite-aicli 的 `config.toml`（`[upstreams.claude] kind="cli" driver="claude" models=[…] max_concurrency=2 timeout_s=300`，`[limits] daily_requests=300`），mode 600；每次启动重写（它是派生物）
- 包内模板经 `load_roles` 校验通过（required roles、能力）

- [ ] **Step 1: 失败的测试**：`base_url_env` 读到环境变量；`base_url` 与 `base_url_env` 同设 → 错误；包内模板 `load_roles` 通过；`cli_models` 返回两个模型；`write_config` 写出的文件能被 `lite_aicli.upstreams.config.load` 读回且 models 一致
- [ ] **Step 2–4:** 红 → 实现 → 绿
- [ ] **Step 5: 提出提交** `feat(client): roles through lite-aicli, model names only in the roles template`

### Task 3: lite-aicli 本地入口挂进 Banyan

**Files:**
- Modify: `backend/src/banyan/main.py`（`create_app(..., aicli_local: Starlette | None = None)`：给了就挂在 `/_aicli`，在前端兜底路由之前）、`backend/pyproject.toml`（import-linter：允许 `banyan.client` 导入 `lite_aicli`）
- Modify: `backend/src/banyan/client/aicli.py`（`local_app(config_path, state_dir, port, token) -> tuple[Starlette, Upstreams]`）
- Test: `backend/tests/integration/test_client_aicli_mount.py`

**Interfaces:**
- 测试做法：loopback 上起一个假 OpenAI 流式服务（参照 C0 S2 的 `fake_chat`）；lite-aicli 配置用 `kind="http"` upstream 指向它（不碰 Claude）；Banyan 用真实的 `RoleClient`（roles 指向 `/_aicli/v1`）在真 uvicorn 上跑

- [ ] **Step 1: 失败的测试**
  - 一个 role 调用经 `/_aicli/v1` 流式拿到假服务的回答，`usage_log` 记下 provider `aicli`
  - `/_aicli/v1/models` 不带 token → 401；`Host: evil.test` → 421
  - `/_aicli/...` 不被前端兜底路由吞掉（未知路径不是 `index.html`）
- [ ] **Step 2–4:** 红 → 实现 → 绿
- [ ] **Step 5: 提出提交** `feat(client): serve lite-aicli's local entrance at /_aicli in the same process`

### Task 4: 忙就暂停

**Files:**
- Modify: `backend/src/banyan/llm/client.py`（`Unavailable` 加 `"busy"`：provider type `liteaicli_busy`，SSE / problem code `aicli_busy`）、`backend/src/banyan/worker/connector.py`（`POLICIES["busy"]`：30 秒）
- Modify: `frontend/src/i18n/*`（`aicli_busy` 中英文案）
- Test: `backend/tests/integration/test_connector_pause.py`（追加）、`backend/tests/unit/test_llm_client.py`（或现有 unavailable 测试处追加）

- [ ] **Step 1: 失败的测试**：provider 回 429 `{"type": "liteaicli_busy"}` → `RoleError.unavailable == "busy"`；后台任务 → `pending`、attempts 不变、`run_after` ≈ 现在 + 30 秒、`last_error` 是忙的标签；交互提问 → SSE `error` 事件 code `aicli_busy`
- [ ] **Step 2–4:** 红 → 实现 → 绿；前端 `pnpm test` 中 i18n 键齐全的测试通过
- [ ] **Step 5: 提出提交** `feat: a busy subscription pauses jobs instead of failing them`

### Task 5: Host 检查、`/v1/meta`、单进程

**Files:**
- Modify: `backend/src/banyan/main.py`（client 版加 `TrustedHostMiddleware(allowed_hosts=["127.0.0.1", "localhost", "[::1]"])`）、`backend/src/banyan/api/system.py`（`GET /v1/meta`）、`backend/src/banyan/cli.py`（client 版 `banyan worker` 退出码 2）、`backend/src/banyan/api/schemas.py`
- Test: `backend/tests/integration/test_client_edition.py`

**Interfaces:**
- `GET /v1/meta`（要 token）→ `{"edition": "server"|"client", "memory_editing": bool, "web_search": bool}`；`memory_editing` = 当前 steward 是 `MemoryEditor`
- 重新生成 `frontend/openapi.json` 与前端 client

- [ ] **Step 1: 失败的测试**：client 设置下 `Host: evil.test` → 400（TrustedHostMiddleware 的码）而 `Host: localhost:8800` → 200；server 设置下 Host 不受限（现状）；`/v1/meta` 两种形态的值；client 版 `banyan worker` 退出码 2 并说明原因
- [ ] **Step 2–4:** 红 → 实现 → 绿；`uv run --no-sync banyan openapi > ../frontend/openapi.json && cd ../frontend && pnpm gen:api && pnpm typecheck`
- [ ] **Step 5: 提出提交** `feat(client): loopback-only Host check, /v1/meta, one process`

### Task 6: `banyan start`

**Files:**
- Create: `backend/src/banyan/client/start.py`（纯函数 + 小的 IO 外壳）
- Modify: `backend/src/banyan/cli.py`（`start` 命令：`--no-browser`、`--port`）
- Test: `backend/tests/unit/test_client_start.py`、`backend/tests/integration/test_client_start_smoke.py`

**Interfaces（可单独测的步骤）：**
- `checks(home: Path, *, environ, run_checks=lite_aicli.doctor.run_checks) -> list[Problem]`：把 lite-aicli 的 `fail` 项翻成用户能照做的句子（没装 Claude Code → 安装链接；没登录 → 打开 `claude` 输入 `/login`）；`warn` 只打印
- `accept_notice(state_dir, ask: Callable[[str], str]) -> bool`：已接受直接 True；否则打印 `NOTICE`，`ask` 返回 `y`/`yes` 才记录
- `running(home) -> int | None`：读 `banyan.lock`（`{"pid":…, "port":…}`），pid 存活且 `GET http://127.0.0.1:<port>/health` 2 秒内答复 → 端口；否则 None（过期锁）
- `pick_port(start=8800, tries=10) -> int`
- `serve(...)`：`ensure_schema` → 写锁 → 起 uvicorn（`create_app(settings, aicli_local=…)`）→ 就绪后打开 `http://127.0.0.1:<port>/#token=<token>`（`webbrowser.open`；`--no-browser` 时打印地址）→ 退出时删锁、关 Upstreams
- 环境：`BANYAN_AICLI_BASE_URL=http://127.0.0.1:<port>/_aicli/v1`、`BANYAN_AICLI_TOKEN=<随机>` 只设在本进程

- [ ] **Step 1: 失败的测试**（单元）：没登录 → 一条带 `/login` 的 Problem；未接受且回答 `n` → False、不写记录；`y` → 写记录；锁里的 pid 不存在 → None；端口被占 → 下一个
- [ ] **Step 2: 冒烟测试**（集成，子进程）：`BANYAN_HOME=<tmp>`、`BANYAN_FAKES=true`（跳过 lite-aicli 检查与入口：fakes 时不挂 `/_aicli`）运行 `banyan start --no-browser --port 0`，读到打印的地址后 `GET /health` 200、带 token 的 `GET /v1/meta` 返回 `edition == "client"`，再运行一次同样的命令 → 打印"已在运行"并退出 0，发 SIGINT 后锁文件消失
- [ ] **Step 3–5:** 红 → 实现 → 绿
- [ ] **Step 6: 提出提交** `feat(client): banyan start — first run, checks, one instance, browser with the token`

### Task 7: 前端

**Files:**
- Modify: `frontend/src/features/auth/TokenGate.tsx`（或 `src/main.tsx` 启动时）：地址栏 `#token=…` → `setToken`，`history.replaceState` 去掉片段
- Modify: `frontend/src/features/memory/MemoryPage.tsx`、`frontend/src/api/endpoints.ts`（`addMemory`、`editMemory`、`meta`）、i18n
- Test: `TokenGate.test.tsx`、`MemoryPage.test.tsx`（追加）

- [ ] **Step 1: 失败的测试**
  - 地址 `/#token=abc` → `getToken() === "abc"`，`location.hash === ""`，直接进入应用（不显示 token 表单）
  - `meta.memory_editing === true` → 记忆页有"新增"表单与每条的"编辑"；提交后列表刷新；空内容按钮不可用
  - `memory_editing === false`（server 版）→ 没有这两个入口（现状不变）
- [ ] **Step 2–4:** 红 → 实现 → 绿；`pnpm lint && pnpm typecheck && pnpm test`
- [ ] **Step 5: 提出提交** `feat(frontend): token from the start URL; write and edit memories on the client edition`

### Task 8: 验收与收尾

- [ ] 全部检查（后端两种数据库、前端 lint / typecheck / test）
- [ ] `/simplify` → Codex review → 分诊 → 修 → 复跑
- [ ] **owner 机器上的真实验收（需要 owner）**：一个新的 `BANYAN_HOME`，已登录 Claude Code，`uv run --no-sync banyan start` → 接受声明 → 浏览器自动打开且已登录 → 建主题、大纲、讲解、提问（真 Claude 经 `/_aicli`）→ 第二次问同一件事命中本地知识库 → 记忆页新增一条记忆 → Ctrl-C → 再次 start 数据都在。记录各步结果
- [ ] 设计 §12 勾 C3、写收尾记录；KB 记决定与经验；提出提交与推送
