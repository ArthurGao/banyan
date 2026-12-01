# Client 版 C4（zip 打包与三平台 CI）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 每个平台一个 zip：下载、解压、双击（或运行）`banyan`，浏览器打开就能用。四个产物在干净的 GitHub Actions runner 上构建并冒烟通过。

**Architecture:** PyInstaller onedir（C0 S3 已验证）。仓库里加 `packaging/`：PyInstaller spec、构建脚本（先 `pnpm build`，把前端放进包内 `banyan/web`，再打包、压 zip）、冒烟脚本（解压到临时目录，fakes 模式启动、查 `/health` `/v1/meta` `/`、发停止信号、确认锁已释放）。新的 workflow `client-build.yml` 在四个 runner 上跑同一套脚本，打 tag 时把 zip 附到 GitHub Release。

**Tech Stack:** PyInstaller ≥ 6、uv、pnpm、GitHub Actions（macos-14 arm64、macos-13 x64、windows-latest、ubuntu-latest）。

**Spec:** `docs/superpowers/specs/2026-12-01-client-edition-design.md` §4 D4，§7 C4；C0 结论（spec §10）；设计 §14。

## Global Constraints

- 用户解压后不需要 Python、uv、Node、Docker、Postgres、Ollama（owner：zip 解压即用）；只需要自己装好并登录的 Claude Code。
- **不把 Claude Code 打进 zip（owner 2026-12-01 选 A）**：`claude-agent-sdk` 自带的 `claude`（约 265 MB）在打包时排除，lite-aicli 找不到自带的就用 PATH 上的 `claude`。
- 打包参数沿用 C0：`--collect-all banyan`、`--copy-metadata genai_prices`、`--recursive-copy-metadata pydantic-ai-slim`；onedir，不用 onefile。
- 版本号来自 `backend/pyproject.toml`；产物名 `banyan-<version>-<os>-<arch>.zip`。
- 不签名（spec D4）；文档写清 macOS 隔离属性与 Windows SmartScreen 的放行步骤。
- 推送分支、打 tag、发 Release 都要 owner 同意。

## 已知限制（不在 C4 内解决）

- Windows 上用真 Claude 要等 lite-aicli 的 Windows driver（它现在用 `env -u` 启动 CLI，POSIX only）；C4 的 Windows 产物能构建、能以 fakes 冒烟，真实调用要等 lite-aicli 那个阶段。
- Codex 与 Gemini CLI 等 lite-aicli 的 A5。

## Review Focus

1. **双击启动**：没有参数时就是 `banyan start`（Finder / 资源管理器双击不带参数）。→ Task 1。
2. **包里少了运行时资源**（模板、prompts、迁移、roles 模板、前端、导出资源、包元数据）：冒烟测试在解压后的目录里逐项验证。→ Task 2。
3. **Windows 停止信号**：子进程用 `CREATE_NEW_PROCESS_GROUP` 启动，发 `CTRL_BREAK_EVENT`，uvicorn 在 Windows 上处理 SIGBREAK；锁随进程释放。→ Task 2。
4. **路径里有空格**（Windows 用户名、解压到 "Downloads/My Apps"）：冒烟把 zip 解压到带空格的目录。→ Task 2。
5. **包内 SQLite 支持 FTS5 trigram**：冒烟调用 `banyan selfcheck`（Task 1）在包内打印并验证。→ Task 1、2。

---

### Task 1: 打包入口与包内资源

**Files:**
- Modify: `backend/src/banyan/cli.py`（`version` 命令；`selfcheck` 命令：包内 SQLite 版本与 FTS5 trigram、前端是否在、roles 模板能否读）
- Create: `packaging/entry.py`（PyInstaller 的入口：没有参数时等于 `start`）、`packaging/banyan.spec`
- Modify: `backend/src/banyan/client/start.py`（`default_frontend_dist` 先找包内 `banyan/web`，C3 已写好查找顺序，这里只确认）
- Test: `backend/tests/unit/test_cli_packaging.py`

**Interfaces:**
- `banyan version` → 打印 `pyproject` 里的版本（`importlib.metadata.version("banyan")`）
- `banyan selfcheck` → 退出码 0 当且仅当：包内 `sqlite3` 能建 `fts5(..., tokenize='trigram')`、`banyan.client` 的 roles 模板可读、`default_frontend_dist()` 不为 None；输出逐项 `ok`/`missing`
- `packaging/entry.py`：`sys.argv` 只有程序名时补上 `start`，然后调用 `banyan.cli.app()`

- [ ] **Step 1: 失败的测试**：`CliRunner` 跑 `version` 输出与 `importlib.metadata.version("banyan")` 一致；`selfcheck` 在有前端 dist（tmp 目录、monkeypatch `default_frontend_dist`）时 0，没有时非 0 且输出含 `frontend: missing`；`entry.argv_for([])` → `["start"]`，`argv_for(["serve"])` 不变
- [ ] **Step 2–4:** 红 → 实现 → 绿
- [ ] **Step 5: 提出提交** `feat(client): version and selfcheck commands, a double-click entry for the packaged build`

### Task 2: 构建与冒烟脚本

**Files:**
- Create: `packaging/build.py`（`uv run --no-sync python packaging/build.py`）、`packaging/smoke.py`、`packaging/README.md`（本地怎么构建、产物在哪）
- Modify: `backend/pyproject.toml`（dev 依赖组 `packaging`：`pyinstaller>=6`）、`.gitignore`（`packaging/build/`、`packaging/dist/`、`backend/src/banyan/web/`）

**Interfaces:**
- `build.py`：`pnpm --dir frontend build` → 复制 `frontend/dist` 到 `backend/src/banyan/web`（构建产物，不进 git）→ PyInstaller（spec）→ 删除包内 `claude_agent_sdk/_bundled`（若在）→ `banyan-<version>-<os>-<arch>.zip` 写到 `packaging/dist/`，zip 内顶层目录 `banyan/`；打印产物路径与大小
- `smoke.py <zip>`：解压到带空格的临时目录 → `banyan selfcheck` 退出 0 → `banyan version` 与 pyproject 一致 → 以 `BANYAN_FAKES=true`、`BANYAN_HOME=<tmp>` 启动 `banyan start --no-browser --port 0`（Windows：`CREATE_NEW_PROCESS_GROUP`）→ 读到地址 → `GET /health` 200、带 token `GET /v1/meta` 的 `edition == "client"`、`GET /` 返回含 `<div id="root">` 的 HTML → 再启动一次打印 "already running" → 停止（POSIX `SIGINT`；Windows `CTRL_BREAK_EVENT`）→ 30 秒内退出、`banyan.lock` 消失；任一步失败退出码非 0 并打印该步

- [ ] **Step 1:** 先写 `smoke.py` 并对 C0 那种手工构建的旧包跑一遍，确认它会因为缺 `selfcheck` 而失败（红）
- [ ] **Step 2:** 写 `build.py` 与 spec，在 macOS arm64 本机构建
- [ ] **Step 3:** `smoke.py` 对本机产物通过（绿）；记录 zip 大小与冷启动时间
- [ ] **Step 4: 提出提交** `build(client): PyInstaller zip build and a smoke test of the extracted package`

### Task 3: 三平台 CI 与 Release

**Files:**
- Create: `.github/workflows/client-build.yml`

**Interfaces:**
- 触发：PR 改动 `backend/**`、`frontend/**`、`packaging/**`；`workflow_dispatch`；tag `client-v*`
- matrix：`macos-14`（arm64）、`macos-13`（x64）、`windows-latest`、`ubuntu-latest`；步骤：checkout → setup-uv、pnpm、Node → `uv sync --locked --group packaging` → `python packaging/build.py` → `python packaging/smoke.py packaging/dist/*.zip` → 上传 zip 为 artifact
- tag 时另一个 job 收集四个 artifact，用 `gh release create` 发布并附 SHA-256 清单（只用 `GITHUB_TOKEN`，不引入第三方 release action）

- [ ] **Step 1:** 写 workflow；`yq` 解析通过
- [ ] **Step 2:** （owner 同意后）推送，四个 runner 都绿；修 runner 上才出现的问题（每个修复先有失败的 run）
- [ ] **Step 3: 提出提交** `ci(client): build and smoke-test the zip on macOS, Windows and Linux; release on client-v* tags`

### Task 4: 给下载的人看的说明

**Files:**
- Create: `docs/client.md`（中英双语：下载哪个 zip、解压、macOS `xattr -dr com.apple.quarantine banyan` 或"仍要打开"、Windows SmartScreen "仍要运行"、先装并登录 Claude Code（`claude` → `/login`）、第一次启动的风险声明、数据在哪、怎么备份、怎么停止）
- Modify: `README.md`（链接）

- [ ] **Step 1:** 写文档；按文档在本机从 zip 走一遍（真 Claude，与 C3 验收相同的步骤，但用解压后的包）
- [ ] **Step 2: 提出提交** `docs(client): how to download, unzip and start Banyan`

### Task 5: 收尾

- [ ] 全部检查；`/simplify` → Codex review → 分诊 → 修 → 复跑
- [ ] 设计 §12 勾 C4（写明 Windows 真实调用待 lite-aicli）；KB 记经验；提出提交与推送
