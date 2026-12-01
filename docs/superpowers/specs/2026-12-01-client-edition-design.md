# Banyan 双形态设计：Server 版与 Client 版

> 状态：**草稿，待 owner 审批**（2026-12-01）。审批后并入 `docs/banyan-design.md`（新增 §14，§12 加 C 阶段），
> 并按本文 §6 修改 `AGENTS.md` 规则 1。标 **[owner]** 的是 owner 在对话里定的；标 **[agent 建议]** 的是代理的选择
> （owner 2026-12-01 说"其他按你认为最合适的做"），审批本文即确认；§9 是决策记录。

## 1. 意图

Banyan 现在只有一种跑法：一组服务（Banyan、llm-steward、Ollama、PostgreSQL，可选 llm-gateway / Tailscale）手工配好后
本机或 VM 上运行。owner 要两种形态：

- **Server 版**：部署在服务器上，浏览器访问。即现有 `deploy/oracle/` 那条路（VM + steward + Postgres + lite-aicli hub）。
- **Client 版**：**下载 Banyan → 本机启动 server → 浏览器打开 `localhost`**。owner 现在在本机就是这么用的，
  只是要把它做成不依赖那一串外部服务、可以下载就用的形态。 **[owner]**

## 2. 目标 / 非目标 / 反目标

**目标**

1. Client 版：**下载一个 zip，解压，运行就能用**（owner 2026-12-01）。启动后浏览器自动打开；首次启动自己建数据目录和数据库，
   不用手写 `.env`，也不用装 Python、uv、Docker、Postgres。 **[owner]**
2. Client 版的模型经本机已登录的 CLI，即 lite-aicli 的本地入口；不需要任何 API key。 **[owner]**
   要支持 **Claude、GPT、Gemini**（owner 2026-12-01）：Claude → Claude Code，GPT → Codex，Gemini → Gemini CLI。
   三个都是 client 版的必需项，lite-aicli 必须先支持 Codex 与 Gemini CLI。DeepSeek 先不做（owner 2026-12-01）。
3. Client 版不需要 Ollama、llm-gateway、llm-steward、Docker、PostgreSQL、Tailscale。 **[owner]**
4. Client 版保留"知识库优先"：本地知识库用 **本地 Markdown 文件**（owner 说 SQLite 或本地 md 都可以，倾向 md）。 **[owner]**
5. Client 版支持 **macOS、Windows、Linux**。 **[owner]**
6. 同一份代码、同一个前端；形态由配置决定，不分叉仓库。 **[agent 建议]**

**非目标（这一轮不做）**

- 桌面壳（Electron / Tauri）、系统托盘、开机自启、自动更新、图形安装器。
- 两种形态之间的数据同步或迁移（§9 数据互通）。
- 多用户；client 版监听非 loopback 地址（手机访问 client 版不在范围内）。
- Client 版的向量检索 / embedding。

**反目标（技术上能跑但算失败）**

- Client 版启动要用户先装 Docker、Postgres 或 Ollama。
- Client 版悄悄用了 API key 计费（lite-aicli 的"非订阅即拒绝"保护必须保留）。
- Server 版因此退化：steward 集成、hub、现有测试与部署不变。
- 为 client 版复制一套业务代码（pipeline、服务层、前端各写两份）。

## 3. 两种形态对照

| 方面 | Server 版（现状不变） | Client 版（新） |
|---|---|---|
| 启动 | systemd / launchd / compose | `banyan start`（前台进程，Ctrl-C 停止） |
| 监听 | `127.0.0.1:8800`，Caddy 或 Tailscale 在前 | 只 `127.0.0.1`，端口被占时自动换一个 |
| Banyan 数据库 | PostgreSQL（schema `banyan`） | **SQLite**（单文件，WAL）[agent 建议，§4 D1] |
| 知识库 / 记忆 | llm-steward（lite-rag + lite-mem） | **本地 Markdown 知识库**（`banyan.knowledge.local`）+ SQLite FTS5 索引 |
| 模型 | roles 文件：API key / gateway / hub facade | lite-aicli **本地入口**（Claude Code / Codex / Gemini CLI 登录），默认 roles 文件随包发 |
| 联网搜索 | Tavily | 默认关；填了 Tavily key 才开 |
| 前端 | 同源托管或 Vercel | 同源托管（打进安装包） |
| API token | 环境变量 | 首次启动生成，存数据目录；启动时经 URL fragment 交给浏览器 |
| 配置来源 | `.env` + roles 文件 | 数据目录里的 `config.toml` 与 `roles.yaml`（首次启动生成，可手改） |

## 4. 方案与取舍（逐项，owner 选）

### D1 Client 版 Banyan 自己的数据库

| 方案 | 做法 | 取舍 |
|---|---|---|
| **A. SQLite（推荐）** | 模型层改成方言无关：`JSONB` → `JSON().with_variant(JSONB, "postgresql")`；`ARRAY(Text)` → 自定义类型（PG 上是 ARRAY，SQLite 上是 JSON 列表）；部分索引同时写 `sqlite_where`；`on_conflict_do_nothing` 按方言选 insert；`server_default now()` → `func.now()`；schema `banyan` 在 SQLite 上用 `schema_translate_map` 去掉；`SKIP LOCKED` / `FOR UPDATE` 在 SQLite 上本来就被忽略，client 版单进程，worker 与 API 同进程 | 三个平台都最稳，零外部进程；代价是两个方言都要测（CI 矩阵），以后的迁移必须写成两边能跑 |
| B. 内嵌 PostgreSQL | 随包带 PG 二进制（如 `pgserver` 这类 wheel），首次启动 initdb 到数据目录 | 业务代码不改；但包体大，Windows 上权限、杀毒、端口问题多，依赖的打包项目维护状况未验证 |
| C. 要求装 Docker | 启动时拉 Postgres 容器 | 违反反目标 1 |

**要改的 PostgreSQL 专有代码（2026-12-01 逐处核对）**，比列类型多，C1 按"中等以上"估：

| 位置 | 现状 | SQLite 下的做法 [agent 建议] |
|---|---|---|
| `models/tables.py` 多处 | `JSONB`、`ARRAY(Text)`、`ARRAY(Uuid)`（`:246`）、`postgresql_where` 部分索引、`:274` 的 `text("now()")` | 上表的类型变体；`ARRAY(Uuid)` 同样存 JSON 列表；`models/base.py` 已用 `func.now()`，只剩 `:274` |
| `jobs/queue.py:104` | `pg_advisory_xact_lock(hashtext(...))` 串行化每日上限检查 | 方言分支：PG 照旧；SQLite 单进程，用进程内 `asyncio.Lock` |
| `jobs/queue.py:72-87`、`services/runs.py:218,259` | 暂停的任务把 `run_after` 设为 `'infinity'`；`func.least`、`extract('epoch', …)` 算下次唤醒 | 暂停改成可移植的表示（新增 `parked` 布尔列，或固定哨兵时间 `9999-12-31`），唤醒时间在 Python 里算；PG 上行为不变，由现有任务测试守住 |
| `services/proposals.py:162-164` | `unnest(proposed_entry_ids)` 与数组重叠 `&&` | 取候选消息后在 Python 里求交集（数据量是单用户级），或 SQLite 用 `json_each`；两方言共用一条查询更好 |
| `models/queue.py:34` | `postgresql.insert(...).on_conflict_do_nothing()` | 按方言选 `postgresql` / `sqlite` 的 insert，两者都有 `on_conflict_do_nothing` |

迁移：Alembic 现有 0001–000x 是 PG 写法。**[agent 建议]** SQLite 走"首次启动 `metadata.create_all` + `alembic stamp head`"，
此后新迁移一律用 `render_as_batch`、两种方言都跑；CI 有一个检查：PG 上 `upgrade head` 得到的结构与 `create_all` 一致。

并发：SQLite WAL + `busy_timeout`；所有写在同一进程，必要时由 `storage.db` 提供一个进程内写锁。SSE 长流不持有写事务
（现有代码先提交占位消息、流结束再写，需在 C0 spike 里核实）。

### D2 本地知识库

| 方案 | 做法 | 取舍 |
|---|---|---|
| **A. Markdown 文件为准 + SQLite FTS5 索引（推荐）** | 每条知识一个 `.md`（YAML frontmatter），索引是派生物，可随时删掉重建；检索用 FTS5 的 BM25 | 人能直接看、改、用 git 备份、放进 Obsidian；索引坏了不丢数据 |
| B. 只存 SQLite | 知识存在 Banyan 的 SQLite 表里 | 最简单，但用户看不到、改不了，失去 md 的意义 |
| C. 给 llm-steward 加轻量模式 | steward 去掉 Postgres / Ollama 依赖 | 动另一个仓库的核心存储层，工作量最大；client 版还要再起一个进程 |

**接缝**：Banyan 已有 `StewardClient` Protocol（`backend/src/banyan/steward/client.py:100-172`），pipeline、worker、记忆页都只认它。
Client 版新增 `banyan.knowledge.local.LocalKnowledge` 实现同一个 Protocol；`main.py` 按形态装配。pipeline（§6）、路径表（§6.4）、
任务表都不变。这要求改 `AGENTS.md` 规则 1（§6）。

**文件布局** **[agent 建议]**

```
<知识库目录>/                         默认 ~/Banyan/knowledge（可配置，放在用户看得见的地方）
  topic-<topic_id>/                   与 collection_name() 一致，一个主题一个目录
    <entry_id>.md                     已生效的条目
  _candidates/<candidate_id>.md       待确认的卡片（原 steward 的 awaiting_user）
  _memory/<memory_id>.md              记忆（见 D5）
<数据目录>/knowledge-index.sqlite      FTS5 索引 + 反馈计数，可删可重建
```

条目文件：

```markdown
---
id: 0193a1b2-…            # UUIDv7，Banyan 现有的 ids.uuid7()；id 以 frontmatter 为准，与文件路径无关
title: TCP 三次握手为何不是两次
status: active            # active | deprecated
tags: [author:ai, source:web]
risk_level: low
source_urls: [https://…]  # web 来源（AGENTS 规则 5）
fetched_at: 2026-12-01T10:00:00Z
valid_to: 2027-06-01T00:00:00Z
created_at: 2026-12-01T10:00:05Z
---
正文 Markdown
```

**Protocol 方法到本地的映射**

| 方法 | 本地实现 |
|---|---|
| `health` | 目录可写、索引可打开 → `ok` |
| `retrieve` | 先同步索引（按文件 mtime 增量扫描，用户手改过的文件也会被收进来），FTS5 BM25 取 top_k；过滤 `status=deprecated` 与过期 `valid_to`（frontmatter 字段优先于标签）；长条目按 `token_budget` 截取命中附近；`include_memory` 时置顶记忆在前、其余按命中 |
| `ensure_collection` | 建目录，返回目录名作 id |
| `create_entry` | `risk_level=high` → 写 `_candidates/`，返回 `candidate_id`；否则直接写主题目录，返回 `entry_id`（对应 steward 的 `review_policy` low/medium → auto） |
| `feedback` | 索引库里按条目累加 helpful / unhelpful（C2：暂不参与排序，也不校验 `retrieval_id`） |
| `deprecate_entry` | 改 frontmatter `status: deprecated` |
| `submit_episode` | 见 D5 |
| `list_memories` / `set_memory_pinned` / `delete_memory` | 读写 `_memory/` |
| `list_candidates` / `decide_candidate` | 读 `_candidates/`；接受 → 移入主题目录；拒绝 → 删除 |

写文件：先写临时文件再原子替换（Windows 上用 `os.replace`）；`idempotency_key` 落在索引库里，重复调用返回同一结果，
满足 worker 的重试语义（AGENTS 规则 6 不变）。

**用户手改知识库的规则**（§9：知识库目录由 Banyan 管理，允许手改）[agent 建议]：
- id 只取 frontmatter 的 `id`，文件可以改名、挪到别的主题目录。
- 改正文、标题、标签：下次检索时增量重新索引。
- 新建的 `.md` 没有 frontmatter：索引时作为该目录主题的条目收录，Banyan 补写 frontmatter（生成 id），且只补写这一次。不在 `topic-*`
  目录下的文件忽略。
- 删除文件：消息里的 `cited_entry_ids` / `proposed_entry_ids` 保留不动（规则 2：只存 id）；界面上那条引用显示"已删除"；
  对已删除的条目调用 `deprecate_entry` 是 no-op，不算错误（worker 不会因此重试）。
- frontmatter 写坏了：跳过这个文件，在 `/health` 里报告，不影响其余检索。

**中文检索**：FTS5 默认分词器不切中文。**[agent 建议]** 用 `trigram` 分词器（SQLite ≥ 3.34，Python 3.12 自带的版本满足；
C0 在三个平台核实），查询短于 3 个字符的词改用 `LIKE`。不引入 jieba（体积与词典）。检索质量比 steward 的混合检索差，
`judge.sufficiency` 照旧把关，不够就走模型——"KB 优先"的安全性不依赖检索质量。

### D3 模型访问

Client 版的 roles 全部指向 lite-aicli 的本地入口（`openai_compatible`，与 A4 的 hub facade 同一种 provider，role 层不改）。
入口怎么起：

| 方案 | 做法 | 取舍 |
|---|---|---|
| **A. Banyan 进程内起 lite-aicli 本地 app（推荐）** | `banyan start` 用 `lite_aicli.local.server.create_app` 在同一 uvicorn 里另开一个 loopback 端口（或挂载子路径），随机 token 只在内存 | 用户只启动一个东西；需 spike 确认流式输出与 Host 检查 |
| B. 子进程跑 `liteaicli serve` | `banyan start` 拉起并看护它 | 多一个进程要管；Windows 上子进程看护更麻烦 |
| C. 让用户自己先跑 `liteaicli serve` | 文档说明 | 违反"一条命令启动" |

不用 httpx 的 `ASGITransport` 直连：它会等整个响应体再返回，流式 token 就没了（C0 核实）。

默认 roles 文件随包发（模型名只在这个文件里，代码里不出现，符合规则 4）；首次启动复制到数据目录。按用户登录的 CLI 生成：
Claude → 便宜 role 用 haiku、强 role 用 sonnet；Codex、Gemini → 各自的快 / 强两档模型（具体名字在 lite-aicli 的 driver 做好后
按其 `/v1/models` 填）。登录了多个 CLI 时，按 Claude → Codex → Gemini 的顺序选第一个，用户可以在数据目录的 `roles.yaml` 里改；
这只是首次生成配置时的选择，不是运行时的 fallback 链（规则 4 不变，调用失败照样报错）。`banyan start` 先做 `liteaicli doctor` 等价的检查
（CLI 已登录、风险声明已接受），不满足就打印该做什么并退出。

**两个前置条件在 lite-aicli 仓库，不在 Banyan：**

1. **Windows**：Claude driver 现在用 `env -u` 启动 CLI 来剥掉会改计费的环境变量（lite-aicli 设计 §5，"POSIX only"，§15 第 8 条）。
   Windows 需要换一种做法（例如一个跨平台的 Python 启动器先删变量再 exec `claude`），并补 Windows 上的测试。
2. **Codex 与 Gemini CLI**（owner 2026-12-01：必须做）：两个 driver 都在 lite-aicli 的 A5，还没开工；ChatGPT 订阅条款在它的设计 §3
   里标为灰色地带，Gemini CLI 的条款还没核对。lite-aicli 的规矩是"每个 driver 只声明它真能做的"（工具调用、结构化输出、流式）；
   Banyan 的 `answer.compose` 需要工具调用，结构化 role 需要结构化输出——某个 CLI 做不到时，默认 roles 不把那个 role 分给它，
   `banyan start` 说明原因。

### D4 下载与安装

**[owner 2026-12-01] 独立可执行文件，不用 wheel + uv。** 用户：下载对应平台的压缩包 → 解压 → 运行 `banyan`（或双击）→ 浏览器打开。
不需要装 Python、uv、Node（Claude Code / Codex / Gemini CLI 本身除外，用户自己装、自己登录）。

做法 [agent 建议]：

| 项 | 选择 | 理由 |
|---|---|---|
| 打包工具 | **PyInstaller `--onedir`**（一个目录 + 一个启动程序） | 生态最成熟，对 pydantic / FastAPI / uvicorn 有现成 hook；`--onefile` 每次启动要解压到临时目录，慢且更容易被杀毒误报，不用。Nuitka 编译慢、对动态导入（pydantic-ai provider、Alembic）更挑，不用 |
| 产物 | `banyan-<版本>-macos-arm64.zip`、`-macos-x64.zip`、`-windows-x64.zip`、`-linux-x64.tar.gz` | 每个平台在自己的 GitHub Actions runner 上构建（PyInstaller 不能交叉编译） |
| 包里有 | Python 运行时、后端全部依赖、前端 `dist/`、prompts、Jinja2 模板与导出资源、默认 roles、Alembic 迁移 | 都按包内资源读取（`sys._MEIPASS` / `importlib.resources`），不依赖源码目录 |
| 包里没有 | llm-steward SDK、asyncpg 等 server 专用依赖 | server 版照旧从源码 / 镜像部署；依赖按 extras 拆为 `server` / `client` |
| 发布 | 本仓库的 GitHub Releases，带 SHA-256 校验和 | 与 lite-aicli 的发布位置一致 |
| 签名 | v1 **不签名**：macOS 用户首次运行要在"系统设置 → 隐私与安全"放行（或 `xattr -d com.apple.quarantine`），Windows 会出 SmartScreen 提示；文档写清步骤 | Apple Developer ID 与 Windows 代码签名证书要付费年费；给 owner 与朋友用够了，公开分发前再做 |
| 版本与升级 | `banyan --version`；不做自动更新，启动时也不联网检查 | 非目标；用户换新目录即升级，数据在数据目录里不受影响 |

C0 spike 要验证：PyInstaller 构建出的程序能起 uvicorn、跑 Alembic / `create_all`、加载 pydantic-ai 的 openai provider、
在进程内起 lite-aicli 本地入口，并能启动外部的 `claude` / `codex` / `gemini` 子进程。

### D5 Client 版的记忆

Server 版的记忆由 lite-mem 抽取（需要 Ollama）。Client 版：

| 方案 | 做法 | 取舍 |
|---|---|---|
| **A. 只有手动与置顶记忆（推荐 v1）** | `submit_episode` 不抽取（只返回 id）；记忆页可以手动新增、编辑、删除、置顶，存为 `_memory/*.md` | 不额外消耗订阅额度；但"自动记住学习者"没了 |
| B. 用模型抽取 | worker 里新 role `memory.extract`（经 lite-aicli 的便宜模型），每个 episode 一次调用 | 接近 server 版体验；每次问答多一次订阅调用，有被限流风险 |

A 需要记忆页加"新增 / 编辑"，目前 server 版的记忆页没有（steward 不提供手动新增）。接口 [agent 建议]：不改 `StewardClient`，
另加一个只有 `LocalKnowledge` 实现的 `MemoryEditor` Protocol（`add_memory`、`update_memory`）；新端点
`POST /v1/memory`、`PATCH /v1/memory/{id}`（沿用现有单数路由，C2 实现） 在没有这项能力的形态下回 404（`problem code: not_supported`），`/v1/meta`
声明 `memory_manual_edit`。这是公开 API 的新增（OpenAPI 与前端生成的 client 都会变），server 版的类型不受影响。

## 5. 架构改动

```
                      ┌─────────────── 同一份代码 ───────────────┐
 banyan serve  (server) ─ Postgres ─ HttpStewardClient ─ roles: key / gateway / hub facade
 banyan start  (client) ─ SQLite   ─ LocalKnowledge    ─ roles: lite-aicli 本地入口
                      └── pipeline / services / worker / api / 前端 不变 ──┘
```

1. **配置**：新增 `BANYAN_EDITION=server|client`（默认 `server`，现有部署不受影响）。`client` 时：`database_url` 默认
   `sqlite+aiosqlite:///<数据目录>/banyan.db`；`steward_url` 必须为空；`knowledge_dir` 必填（有默认值）；`frontend_dist` 指向包内资源；
   绑定地址只能是 loopback（否则启动失败）。不混搭：client 版不能接 steward，server 版不能用本地知识库 **[agent 建议]**。
2. **数据目录**：用 `platformdirs` —— macOS `~/Library/Application Support/Banyan`，Windows `%APPDATA%\Banyan`，
   Linux `~/.local/share/banyan`；放 `banyan.db`、`knowledge-index.sqlite`、`config.toml`、`roles.yaml`、日志。知识库 md 默认
   `~/Banyan/knowledge`（用户看得见）。
3. **`banyan start`**（新 CLI 命令）：检查 lite-aicli 前置条件 → 首次运行生成 token、config、roles → 建库 / 迁移 → 选端口 →
   起 API + worker + lite-aicli 本地入口 → 打开浏览器到 `http://127.0.0.1:<port>/#token=<token>`。重复运行检测到已在跑就只打开浏览器。
4. **鉴权**：仍要求 API token（本机其他程序、浏览器里别的网页都可能访问 loopback）。前端从 URL fragment 读 token 存起来并清掉地址栏；
   API 加 `Host` 头检查（只接受 `127.0.0.1` / `localhost`），防 DNS rebinding。
5. **能力声明**：`GET /v1/meta` 返回 `edition` 与能力（`web_search`、`memory_extraction`、`memory_manual_edit`、`kb_review`），
   前端据此隐藏或调整入口；`/health` 的 steward 段在 client 版改报本地知识库。
6. **依赖**：`asyncpg` 与 `aiosqlite` 都装（或用 extras `banyan[server]` / `banyan[client]`）；`lite-aicli` 的 extras 按形态：
   server `[hub]`，client `[claude,serve]`。`uvicorn[standard]` 在 Windows 上没有 uvloop，确认不影响。
7. **import-linter**：`banyan.knowledge.local` 与 `banyan.steward` 平级，都只被 `main.py` 装配；业务层只依赖 Protocol。

## 6. 对现有规则与设计的修改（需 owner 同意）

- **AGENTS.md 规则 1** 改为：知识与记忆只经 `StewardClient` Protocol。Server 版的实现是 llm-steward（`banyan.steward`）；
  Client 版的实现是本地 Markdown 知识库（`banyan.knowledge.local`）。Banyan 仍然不导入 `lite_rag`、`lite_mem`、`mem0`，
  不调它们的 HTTP，也不写向量。
- **规则 2**："steward 拥有治理后的知识"在 client 版里变成"知识库目录拥有知识"，Banyan 的数据库仍只存 id。
- **规则 6、7、8、9、10** 不变。规则 8 增加 `-m client_live`：真 lite-aicli + 真 Claude 登录，只在 owner 机器手动跑。
- **规则 11**：client 版单用户，`BANYAN_USER_ID` 照旧。
- 设计文档：§2 关键决策加一行，§3 架构图加 client 形态，§8 注明本地实现，新增 §14（本文内容），§12 加 C 阶段。

## 7. 阶段（审批后再细化成实施计划）

| 阶段 | 内容 | 验收 |
|---|---|---|
| **C0 spike（丢弃式）** | SQLite 跑通现有集成测试的一个子集；FTS5 trigram 中文检索在三平台可用；lite-aicli 本地 app 在 Banyan 进程内流式输出 | 一页结论，决定 D1 / D3 是否成立 |
| **C1 方言无关的数据库** | 模型与查询改为 PG / SQLite 都能跑；测试套件按 `BANYAN_TEST_DB` 跑两遍；CI 两个方言 | 全部后端测试在 PG 与 SQLite 上都绿；PG 上结构与之前一致（server 版零变化） |
| **C2 本地知识库** | `LocalKnowledge` 实现 Protocol 全部方法，fakes 风格的单测 + Protocol 契约测试（同一套用例跑 FakeSteward、LocalKnowledge） | 路径表 §6.4 的用例在 client 装配下全部通过；手改 md 后能被检索到 |
| **C3 client 形态与启动** | `BANYAN_EDITION`、数据目录、`banyan start`、token 交接、Host 检查、`/v1/meta`、默认 roles、前端按能力显示、记忆手动编辑（若选 D5-A） | 一台干净机器（无 Postgres / Ollama / steward）上从安装到完成一遍学习流程 |
| **C4 打包与三平台 CI** | PyInstaller onedir；GitHub Actions 在 macOS（arm64、x64）/ Windows / Linux 上构建，解压产物、`banyan start --no-browser`、用 FakeLLM 跑冒烟（建主题 → 讲解 → 提问 → 入本地知识库 → 再问命中）；打 tag 时发 Release | 四个产物在干净 runner 上冒烟通过 |
| **lite-aicli（另一仓库，必需）** | L-W：Windows 上的 Claude driver（替换 `env -u`）；A5：Codex driver 与 Gemini CLI driver | 在 lite-aicli 自己的流程里验收并发版；Banyan 升级 pin 后在三平台用真 CLI 手动跑一遍 `-m client_live` |

**完成的定义**：三平台 × 三种 CLI（Claude Code、Codex、Gemini CLI）都能完成一遍学习流程。lite-aicli 的工作与 C0–C3 并行。
Banyan 这边不必等它，C0–C3 用 Claude 先开发和验收。

每个阶段照 `CLAUDE.md` 的 stage close-out（/simplify → Codex review → 分诊 → 修 → 复跑 → 记录）。

## 8. 风险

- **SQLite 与 PG 行为差异**：时间戳时区、JSON 比较、大小写、事务隔离。缓解：两方言跑全套测试，不只是冒烟。
- **检索质量**：BM25 + trigram 比混合检索差，命中率会下降；由 sufficiency 判定兜底，代价是更多模型调用（消耗订阅额度）。
- **订阅条款**：client 版把订阅给一个应用用，lite-aicli README 已说明风险；Codex 渠道为灰色地带。
- **Windows**：lite-aicli 与 Banyan 目前都没在 Windows 上测过；路径、文件锁（md 被编辑器占用时替换失败）、编码（全部显式 UTF-8）。
- **用户手改 md**：frontmatter 写坏 → 该文件跳过并在 `/health` 报告，不让检索整体失败。

## 9. 决策记录（2026-12-01）

owner 直接定的：

- 分发用**独立可执行文件**，不走 wheel + uv（D4）。
- 模型支持 **Claude、GPT（Codex）、Gemini（Gemini CLI）**；DeepSeek 先不做；lite-aicli 必须补上 Codex 与 Gemini driver（D3）。
- 三平台：macOS、Windows、Linux。
- 本地知识库用 Markdown（D2）。

owner 说"其他按代理认为最合适的办法做"，所以下面这些是**代理的选择**，owner 审设计时可以改：

| 问题 | 选择 | 理由 |
|---|---|---|
| Client 版数据库（D1） | SQLite；server 版保留 PostgreSQL | 三平台最稳，零外部进程 |
| 记忆（D5） | 只做手动与置顶，不自动抽取 | 不额外消耗订阅额度，减少被限流 |
| 知识库目录归属 | Banyan 管理，允许手改（D2 的规则） | id 稳定、解析严格；当成 Obsidian vault 的需求以后再说 |
| 混搭 | 不支持：client 版只用本地知识库，server 版只用 steward | 装配与测试矩阵最小 |
| 数据互通 | 不做导入导出；id 统一用 UUIDv7，md 格式自带全部元数据，以后要做时不必改格式 | 非目标，但不堵路 |
| 给谁用 | owner 与朋友，各用自己的订阅（与 lite-aicli 定位一致）；错误提示与安装文档按"没看过源码的人"来写 | — |
| 发布顺序 | 不分批：三种 CLI × 三平台都齐了才算完成（§7）；Banyan 先用 Claude 开发 | owner 说 Codex 与 Gemini 必须做 |

## 10. C0 结论（2026-12-01，macOS arm64）

三项都成立，C1 可以开始。spike 代码丢弃，不进仓库。

| 项 | 结果 | 证据 | 对设计的影响 |
|---|---|---|---|
| S1 FTS5 trigram 中文 | 成立 | SQLite 3.50.4：`三次握手`、`asyncio` 都是 top-1 命中；查询计划 `SCAN kb VIRTUAL TABLE INDEX 0:M2`（走了 trigram 索引）；2 字词 `握手`、`调度` 用 `LIKE` 回退命中；`%` 已转义，不当通配符 | D2 照原设计。三平台在 C4 的 CI 上核对（这次没推送 GitHub Actions：推送需要 owner 同意） |
| S2 进程内 lite-aicli 流式 | 成立 | 同一进程里三个 uvicorn server（宿主 app、`lite_aicli.local.server.create_app`、loopback 上的假 OpenAI 上游，每 200 ms 吐一块）。Pydantic AI 的 OpenAI provider 流式调用：第一块 0.133 s 到、总共 1.658 s，说明不是等全部生成完才返回。Host `127.0.0.1:B` 与 `localhost:B` 回 200，`evil.test` 回 421。关闭干净 | D3 选方案 A：同进程另开一个 loopback 端口，不用子进程 |
| S3 PyInstaller onedir | 成立（需加参数） | 拷到另一个目录后运行：`selftest` 0.38 s（包内 SQLite 3.50.4 的 trigram、导出模板 654 KB、10 个 prompt、SQLite `create_all`、子进程 `claude --version` → `2.1.333`）；`banyan openapi` 30 个路径；`banyan serve`（fakes，PG）约 1 s 就绪，`/health` ok，深链接返回前端 `index.html`，`/v1/topics` 200。目录 113 MB | 打包必须加 `--copy-metadata genai_prices` 与 `--recursive-copy-metadata pydantic-ai-slim`（否则 `importlib.metadata` 找不到包，启动即崩），并 `--collect-all banyan`。Banyan 真实表结构的 SQLite `create_all` 要等 C1 完成，放到 C4 的包内冒烟里验 |
