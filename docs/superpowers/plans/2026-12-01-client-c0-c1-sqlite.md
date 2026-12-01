# Client 版 C0（可行性 spike）+ C1（方言无关的数据库）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 先验证 client 版三个关键假设（SQLite 中文全文检索、PyInstaller 打包、进程内 lite-aicli 流式输出），再让 Banyan 后端在
PostgreSQL 与 SQLite 上都能跑通全部测试，同时 server 版（PostgreSQL）的结构与行为保持不变。

**Architecture:** 模型层用可移植的列类型（PG 上仍是 JSONB / ARRAY / timestamptz）；查询里去掉 PG 专有函数，时间比较一律用
Python 端的 UTC 绑定参数；任务队列的"暂停"改为固定哨兵时间，PG 上用一个新迁移把旧的 `'infinity'` 换掉；SQLite 建库走
`create_all + stamp head`。测试套件按 `BANYAN_TEST_DATABASE_URL` 的方言跑，CI 两个方言各跑一遍。

**Tech Stack:** Python 3.12, SQLAlchemy 2 async, asyncpg, aiosqlite（新增）, Alembic, pytest, GitHub Actions。

**Spec:** `docs/superpowers/specs/2026-12-01-client-edition-design.md`（§4 D1、D3、D4，§7 C0 / C1）。之后的计划：C2 本地知识库、
C3 client 形态与启动、C4 打包与三平台 CI、lite-aicli（Windows + Codex + Gemini driver，另一仓库）各一份，C0 结论出来后再写。

## Global Constraints

- Server 版零变化：PostgreSQL 上 `alembic upgrade head` 的结构 = 现在的结构 + 本计划的一个数据迁移；`alembic check` 无差异。
- 不改已应用的迁移（backend AGENTS 规则 8）；新迁移从 `0010` 开始。
- `jobs/` 仍只依赖 `storage` 原语与标准库（import-linter 合约不变）。
- 测试不碰真实 LLM / steward / 搜索（AGENTS 规则 8）。
- 代码、注释、提交信息用英文；设计文档用中文。
- 每个阶段结束走 `CLAUDE.md` 的 stage close-out（/simplify → Codex review → 分诊 → 修 → 复跑 → 记录）。
- 提交需 owner 对该次提交的明确同意（全局规则）；下面的 "Commit" 步骤是"提出提交并等待"。

## Review Focus

1. **时区**：SQLite 不存时区。读回的 `datetime` 必须是 aware UTC，否则与 `utcnow()` 比较直接 `TypeError`。→ Task 3 的往返测试。
2. **部分唯一索引**：`branches` 的 main 支线唯一、`messages` 的 streaming 唯一、`jobs` 的 dedupe 唯一、`generation_runs` 的活跃唯一。
   SQLite 若丢了 `WHERE`，约束要么失效，要么变成全表唯一。→ Task 3 的约束测试。
3. **并发写**：SSE 答案在写、worker 同时提交任务时，SQLite 报 `database is locked`。→ Task 2 的 busy_timeout 测试 + Task 6 全套跑通。
4. **暂停的任务被唤醒**：哨兵时间换掉 `'infinity'` 后，`next_due_s` 不能把暂停任务算成"到期"（否则 worker 空转）。→ Task 4。
5. **PG 上已有的 `'infinity'` 行**：线上库升级后旧的暂停任务必须仍是暂停。→ Task 4 的迁移测试。
6. **超时的流式消息清扫**：`worker/sweep.py:20` 用 JSONB 的 `||` 追加 path，在 SQLite 上会直接报错，导致卡住的"生成中"消息永远清不掉。→ Task 4 的清扫测试。

---

## C0 — 可行性 spike（丢弃式，不进主分支）

在分支 `spike/client-c0` 上做，代码不合并，只把结论写进设计文档 §14。每项有明确的"成立 / 不成立"判据。

### Task 1: 三项 spike

**Files:**
- Create（丢弃）: `spike/fts_trigram.py`, `spike/aicli_inproc.py`, `spike/banyan.spec`
- Modify: `docs/superpowers/specs/2026-12-01-client-edition-design.md`（新增 "C0 结论" 一节）

- [ ] **S1 FTS5 trigram 中文检索**：用 Python 自带 `sqlite3` 建 `fts5(title, content, tokenize='trigram')`，插 20 条中英混合条目
  （例：`TCP 三次握手为何不是两次`、`Python asyncio 事件循环`），查询 `三次握手`、`asyncio`、`握手`（2 字，走 `LIKE` 回退）。
  判据：前两个查询 top-1 命中正确条目；`握手` 用 `LIKE` 命中。本机已确认 SQLite 3.50.4 支持 trigram；在 GitHub Actions 的
  `macos-latest`、`windows-latest`、`ubuntu-latest` 上用 `actions/setup-python` 的 3.12 跑同一脚本（一个临时 workflow），三平台都打印
  `fts5 trigram ok`。
- [ ] **S2 进程内 lite-aicli 流式**：一个 uvicorn 进程里跑两个 server（`asyncio.gather` 两个 `uvicorn.Server`）：Banyan 的 app 在
  端口 A，`lite_aicli.local.server.create_app(upstreams, port=B, local_token=<随机>)` 在端口 B；upstream 用 `kind="http"` 指向一个
  loopback 上的假 OpenAI 流式服务（每 200 ms 吐一个 chunk）。用 Pydantic AI 的 OpenAI provider（`base_url=http://127.0.0.1:B/v1`）流式调用。
  判据：第一个 chunk 在 < 500 ms 内到达（不是等全部生成完）；请求带 `Host: 127.0.0.1:B`、`localhost:B` 都被 lite-aicli 的 Host 检查放行，
  `Host: evil.test` 被拒；Ctrl-C 后两个 server 都干净退出。挂载方式与启动 / 关闭的完整生命周期在 C3 用 app 级测试覆盖，C0 只证明可行。
- [ ] **S3 PyInstaller onedir**：`pyinstaller --onedir` 打包一个入口：调用 `banyan.cli:app` 的 `serve`，`BANYAN_DATABASE_URL` 指向
  SQLite（用 S2 之外的最小 app 也可，只要导入 `banyan.main.create_app`）。打包出的目录拷到另一个路径后运行。
  判据（全部在拷走后的目录里运行）：
  - `/health` 返回 200；
  - `banyan openapi` 能打印 spec；
  - 对一个空 SQLite 文件跑 `create_all`（证明模型与 Alembic 资源在包里）；
  - 首页返回前端 `index.html`（放一个最小 `dist/`）；
  - 用包里的 Jinja2 导出模板渲染一次 HTML；
  - 在包内用 `asyncio.create_subprocess_exec` 启动外部的 `claude --version`，能拿到输出（PATH 继承正常）；
  - 打印包内 SQLite 的 `sqlite_version`，用它建一次 `fts5 trigram` 表——client 实际用的是打进包的 SQLite，不是系统 Python 的。

  记录目录大小与冷启动时间。C0 只在 macOS 上打包；四个产物（macOS arm64 / x64、Windows、Linux）在干净 runner 上解压运行，是 C4 的验收关口。
- [ ] **记录结论**：每项写"成立 / 不成立 + 证据（命令输出摘要）+ 对设计的影响"。任一不成立 → 停下，带结论回 owner，不进入 C1。
- [ ] **提出提交**（只提交设计文档的改动）：`docs: client edition C0 spike results`

---

## C1 — 方言无关的数据库

### Task 2: 引擎与配置接受 SQLite

**Files:**
- Modify: `backend/pyproject.toml`（依赖加 `aiosqlite>=0.20`）、`backend/src/banyan/storage/db.py:21-49`
- Test: `backend/tests/unit/test_db_engine.py`（新建）

**Interfaces:**
- Produces: `storage.db.is_sqlite(url: str | URL) -> bool`；`create_engine(url, *, schema)` 对 `sqlite+aiosqlite` 返回的引擎每个连接都设
  `PRAGMA journal_mode=WAL`、`PRAGMA busy_timeout=5000`、`PRAGMA foreign_keys=ON`（用 `event.listens_for(engine.sync_engine, "connect")`）；
  `prepare_schema(engine, schema)` 在 SQLite 上什么也不做。其它方言仍抛 `ValueError`。

- [ ] **Step 1: 写失败的测试**

```python
async def test_sqlite_engine_sets_pragmas(tmp_path):
    async with engine_scope(f"sqlite+aiosqlite:///{tmp_path}/b.db", schema="banyan") as engine:
        await prepare_schema(engine, "banyan")  # no-op, must not raise
        async with engine.connect() as conn:
            assert (await conn.scalar(text("PRAGMA journal_mode"))) == "wal"
            assert (await conn.scalar(text("PRAGMA busy_timeout"))) == 5000
            assert (await conn.scalar(text("PRAGMA foreign_keys"))) == 1

def test_other_backends_still_refused():
    with pytest.raises(ValueError, match="mysql"):
        create_engine("mysql+aiomysql://x/y", schema="banyan")
```

- [ ] **Step 2: 跑，确认失败**：`cd backend && uv run pytest tests/unit/test_db_engine.py -v` → FAIL（`Banyan needs PostgreSQL, got 'sqlite'`）
- [ ] **Step 3: 实现**（`uv add aiosqlite`；`create_engine` 按 `url.get_backend_name()` 分支；PG 分支不动）
- [ ] **Step 4: 跑，确认通过**；再跑 `uv run mypy && uv run lint-imports`
- [ ] **Step 5: 提出提交** `feat(storage): accept a SQLite engine (WAL, busy timeout, foreign keys)`

### Task 3: 可移植的列类型与索引

**Files:**
- Create: `backend/src/banyan/models/types.py`
- Modify: `backend/src/banyan/models/base.py:30-36`、`backend/src/banyan/models/tables.py`（全部 `JSONB` / `ARRAY` / `DateTime(timezone=True)`
  / `postgresql_where` 处，`:274` 的 `text("now()")` → `func.now()`）
- Test: `backend/tests/unit/test_portable_types.py`（新建，SQLite 内存库）

**Interfaces:**
- Produces（`banyan.models.types`）：
  - `Json = JSON().with_variant(JSONB(), "postgresql")`
  - `StrList`：`TypeDecorator`，PG 上 `ARRAY(Text)`，其它方言 `JSON`；Python 值 `list[str]`
  - `UuidList`：同上，PG 上 `ARRAY(Uuid)`；Python 值 `list[uuid.UUID]`（SQLite 存字符串列表，读回转 `UUID`）
  - `UtcDateTime`：`TypeDecorator(DateTime(timezone=True))`；写入时拒绝 naive（`ValueError`）并转 UTC；SQLite 读回补 `tzinfo=UTC`
  - 每个部分索引同时写 `postgresql_where=` 和 `sqlite_where=`（同一个 `text(...)` 条件）

- [ ] **Step 1: 写失败的测试**（在 SQLite 上 `Base.metadata.create_all` 后）

```python
async def test_datetimes_come_back_aware_utc(sqlite_sessions):
    # write a Topic with created_at = 2026-12-01T10:00:00+13:00, read it back
    assert topic.created_at == datetime(2026, 11, 30, 21, 0, tzinfo=UTC)
    assert topic.created_at.tzinfo is not None

async def test_lists_round_trip(sqlite_sessions):
    # Message.cited_entry_ids = ["a", "b"]; GenerationRun.node_ids = [uuid7(), uuid7()]
    assert msg.cited_entry_ids == ["a", "b"]
    assert all(isinstance(n, uuid.UUID) for n in run.node_ids)

async def test_partial_unique_indexes_hold_on_sqlite(sqlite_sessions):
    # all four partial unique indexes in tables.py (:94-102, :121-129, :225-236, :255-262):
    # two main branches on one node -> IntegrityError; two side branches on one node -> both commit
    # two STREAMING messages on one branch -> IntegrityError; one streaming + one done -> ok
    # two active (running/paused/budget_exhausted) runs on one topic -> IntegrityError; one active + one done -> ok
    # two pending jobs with dedupe_key "k" -> IntegrityError; one pending + one done with "k" -> ok

def test_naive_datetime_refused():
    with pytest.raises(ValueError, match="naive"):
        UtcDateTime().process_bind_param(datetime(2026, 1, 1), sqlite_dialect)
```

- [ ] **Step 2: 跑，确认失败**：`uv run pytest tests/unit/test_portable_types.py -v` → FAIL（`ImportError: banyan.models.types`）
- [ ] **Step 3: 实现** `models/types.py` 并替换 `tables.py` / `base.py` 里的类型
- [ ] **Step 4: 跑新测试通过**
- [ ] **Step 5: PG 结构不变**：`BANYAN_DATABASE_URL=<dev PG 临时库> uv run banyan migrate && uv run alembic check`
  → `No new upgrade operations detected.`（`alembic check` 在 PG 上比对模型与库；`TypeDecorator` 需实现 `compare_against_backend`
  或在 `env.py` 的 `compare_type` 里把它们解包成底层 PG 类型，二者选其一，以无差异为准）。随后 `uv run pytest` 全套（PG）绿。
- [ ] **Step 6: 提出提交** `refactor(models): portable column types (JSON, lists, UTC datetimes) and partial indexes on both dialects`

### Task 4: 任务队列去掉 PG 专有写法

**Files:**
- Modify: `backend/src/banyan/jobs/queue.py:69-104`（`next_due_s`、`claim`，以及文件内全部 `func.now()`）、
  `backend/src/banyan/services/runs.py:218,257,259`、`backend/src/banyan/worker/sweep.py:17-21`（`func.now()` 与 JSONB `||`）、
  `services/answers.py:375`、`services/proposals.py:163`
- 先做清单：`rg -n "func\.now\(\)|server_default" src/banyan`，每一处标为"查询里的时间 → 改成 Python 绑定参数"或"列默认值 → 保留"，
  把清单贴进提交说明。列默认值保留的理由：这些列都有 Python 端的 `default=utcnow`，Core 的 `insert().values()` 同样会用上它，
  `server_default` 只在 SQL 绕过 SQLAlchemy 插入时才起作用。
- Create: `backend/src/banyan/migrations/versions/0010_park_jobs_at_sentinel.py`
- Test: `backend/tests/integration/test_jobs.py`（新增用例）、`backend/tests/integration/test_park_migration.py`（新建，仅 PG）

**Interfaces:**
- Produces: `banyan.jobs.queue.PARKED = datetime(9999, 12, 31, tzinfo=UTC)`（暂停任务的 `run_after`）；`JobQueue.claim` 在 SQLite 上用
  模块级的 `asyncio.Lock`（同一进程里所有 `JobQueue` 实例共用；client 版只有一个进程）代替 `pg_advisory_xact_lock`（PG 分支不变；判断方言用 `s.bind.dialect.name`）。
- 规则：查询中的"现在"一律是 Python 端 `utcnow()` 绑定参数，不再用 `func.now()`（列的 `server_default` 保留）。
  `next_due_s` 用两条标量查询取 `min(run_after where run_after < PARKED)` 与 `min(locked_at) + lease`，在 Python 里取较小者减 `utcnow()`。

- [ ] **Step 1: 写失败的测试**

```python
async def test_parked_job_is_not_due(queue, sessions):
    # enqueue one job, set run_after = PARKED
    assert await queue.next_due_s({"node_explain"}) is None
    assert await queue.claim({"node_explain"}) is None

async def test_cap_holds_under_concurrent_claims(queue):
    # caps={"node_explain": 1}, three due jobs, 5 concurrent claim() calls
    assert sum(c is not None for c in results) == 1
```

```python
async def test_sweep_marks_stale_stream_failed(sessions):  # runs on both dialects (Task 6)
    # a STREAMING message with updated_at = utcnow() - 2h, path = [{"step": "retrieve"}]
    assert await sweep_stale_streams(sessions, older_than_s=3600) == 1
    # message.status == FAILED and message.path == [{"step": "retrieve"}, INTERRUPTED]
```

`sweep.py` 改为：先查出过期的 streaming 消息（Python 端 cutoff），再逐条把 `path + [INTERRUPTED]` 写回，并以
`status == STREAMING` 为条件更新（compare-and-set），这样与正在提交的答案并发时不会覆盖。

`test_park_migration.py`（PG）：迁移到 `0009`，插一个 `run_after = 'infinity'` 的 pending 任务，升级到 `0010`，断言 `run_after == PARKED`
且 `next_due_s` 返回 `None`。

- [ ] **Step 2: 跑，确认失败**：`uv run pytest tests/integration/test_jobs.py -k "parked or cap_holds" tests/integration/test_park_migration.py -v`
  → `PARKED` 不存在 / 迁移不存在
- [ ] **Step 3: 实现** 队列改动与迁移 `0010`（`UPDATE jobs SET run_after = '9999-12-31 00:00:00+00' WHERE run_after = 'infinity'`；
  downgrade 反向）。`0010` 只对 PostgreSQL 有意义：开头判断 `op.get_bind().dialect.name != "postgresql"` 就直接返回
  （SQLite 库在 `0010` 之后才会出现，`create_all + stamp` 建出来就没有 `'infinity'` 行）。`runs.py` 两处 `text("'infinity'")` → `PARKED`。
  SQLite 的锁只在有 cap 时用：任务被两个 claim 同时取走的问题，已经由 `claim` 里的 compare-and-set 挡住（`queue.py:131-140`，
  只有一条 UPDATE 能匹配上），锁只负责"数完再取"这一段不被插队。client 版只有一个进程，由 C3 在配置里强制。
- [ ] **Step 4: 改测试里用 PG 专有 SQL 造数据的地方**：
  - `test_jobs.py:303`、`test_connector_pause.py:105` 写 `'infinity'` → 改成 `PARKED`；
  - `test_connector_pause.py:60` 的 `text("now()")`、`test_aicli_e2e.py:238` 的 `text("now() + interval '30 minutes'")` → 改成
    `utcnow()`、`utcnow() + timedelta(minutes=30)`；
  - `test_generation_runs.py:342` 只改注释。

  这些都是**造测试数据**，不是断言：表示法变了，造数据跟着变，断言一行不动。这是本计划唯一改动已有测试的地方，原因写进提交信息。
- [ ] **Step 5: 跑全套 PG 测试**：`uv run pytest` 全绿
- [ ] **Step 6: 提出提交** `refactor(jobs): park jobs at a sentinel time and compare times in Python (portable queue)`

### Task 5: 服务层去掉 PG 专有写法

**Files:**
- Modify: `backend/src/banyan/services/runs.py:16,105-125,283`（`distinct_on`、`Job.payload[...].astext`）、
  `backend/src/banyan/services/proposals.py:155-167`（`unnest`、`&&`）、`backend/src/banyan/models/queue.py:5,24-35`（PG 专有 `insert`）
- Test: 现有 `tests/integration/test_generation_runs.py`、`test_writeback.py`、`test_jobs.py` 覆盖行为；本任务不加新断言，
  由 Task 6 在 SQLite 上跑它们证明可移植。

**Interfaces:**
- `runs.py`：`distinct_on(Branch.node_id)` → 每个节点取最新一条的可移植写法（`row_number() over (partition by node_id order by created_at desc) = 1`
  的子查询）；`.astext` → `.as_string()`（`Json` 类型上两方言都支持）。
- `proposals.expired_entries`：查出 `valid_to < utcnow()` 且 `proposed_entry_ids` 非空的消息的 `proposed_entry_ids`，在 Python 里与
  `entry_ids` 求交（单用户数据量）。
- `models/queue.enqueue`：按 `s.bind.dialect.name` 选 `sqlalchemy.dialects.postgresql.insert` 或 `sqlalchemy.dialects.sqlite.insert`，
  两者都 `.on_conflict_do_nothing()`。

- [ ] **Step 1: 实现上述三处**
- [ ] **Step 2: PG 全套**：`uv run pytest` 全绿（行为不变的证据）
- [ ] **Step 3: 确认没有遗漏**：
  `rg -n "dialects.postgresql|\.astext|\.op\(|func\.(unnest|least|greatest|extract|pg_|hashtext|to_regclass|array_)|'infinity'|interval '|func\.now\(\)|text\(\"" src/banyan tests --glob '!migrations/versions/**'`
  预期只剩三类：`models/base.py` 的 `server_default=func.now()`；`models/types.py` 的方言变体；`storage/db.py` 与 `jobs/queue.py` 里
  明确按方言分支的代码。其余每个命中要么改掉，要么在提交说明里写明它为什么不受方言影响。
- [ ] **Step 4: 提出提交** `refactor(services): portable queries for runs, proposals and enqueue`

### Task 6: 测试套件在 SQLite 上跑通

**Files:**
- Create: `backend/src/banyan/storage/bootstrap.py`
- Modify: `backend/tests/conftest.py:47-100`、`backend/src/banyan/cli.py:59-65`（`migrate` 命令）、`backend/src/banyan/migrations/env.py`
- Test: 全套

**Interfaces:**
- Produces: `storage.bootstrap.ensure_schema(url: str, schema: str) -> None`：PG → `alembic upgrade head`（现状）；SQLite → 库里没有
  `alembic_version` 时 `Base.metadata.create_all` 再 `alembic stamp head`，已有时 `alembic upgrade head`（以后的迁移须 `render_as_batch=True`，
  在 `env.py` 里对 SQLite 打开）。`banyan migrate` 改调它。C3 的首次启动也调它。
- `conftest.py`：`require_test_database_url()` 接受 `postgresql…` 或 `sqlite+aiosqlite…`。fixture 的生命周期按方言分开：
  - PG 照旧：drop / create `banyan_test` schema；
  - SQLite：每个测试在 `tmp_path` 下新建一个文件，不建 schema，也不 `DropSchema`。

  `migrated_url` 调 `ensure_schema`。
- `tests/integration/test_app.py:21-26` 用 PG 的 `to_regclass('banyan_test.alembic_version')` 来确认迁移跑过 → 改成两个方言都能用的
  `inspect(conn).has_table("alembic_version")`，外加读 `alembic_version.version_num == <head>`。断言的事实没变（版本表存在且在 head），
  只是换了查法；原因写进提交信息。
- SQLite 的迁移规则：`SQLITE_BASELINE = "0010"`（定义在 `storage/bootstrap.py`）。SQLite 库从 baseline 起步（`create_all + stamp`），
  只执行 baseline 之后的迁移。所以 `0011` 起每个迁移都必须能在 SQLite 上跑：用 `render_as_batch`，涉及数据的部分按方言分支。

- [ ] **Step 1: 写失败的测试** `tests/integration/test_bootstrap.py`：

```python
async def test_sqlite_bootstrap_is_idempotent(tmp_path):
    url = f"sqlite+aiosqlite:///{tmp_path}/b.db"
    await asyncio.to_thread(ensure_schema, url, "banyan")
    await asyncio.to_thread(ensure_schema, url, "banyan")  # second run: upgrade, no create
    # alembic_version == current head revision id; table names == set(Base.metadata.tables)

async def test_sqlite_upgrade_runs_revisions_after_baseline(tmp_path):
    # create_all + stamp SQLITE_BASELINE, then upgrade head through ensure_schema:
    # every revision in ScriptDirectory between baseline and head runs without error on SQLite
    # (today the range is empty; the test guards future revisions)
```

结构漂移的防线：PG 上 `alembic check`（迁移出的库 vs 模型元数据，Task 3 / Task 7）。SQLite 的 `create_all` 直接从同一份元数据建表，
两者一致是构造上保证的，不需要另做比较。

- [ ] **Step 2: 跑，确认失败**（`ensure_schema` 不存在）
- [ ] **Step 3: 实现** `bootstrap.py`、`conftest.py`、`env.py`、`cli.migrate`
- [ ] **Step 4: SQLite 全套**：`BANYAN_TEST_DATABASE_URL=sqlite+aiosqlite:///unused uv run pytest`（URL 只用来选方言，文件在 tmp_path）。
  预期第一次有失败：逐个看，属于方言差异的修在产品代码里（不改断言、不跳过）；每修一类先确认它在 SQLite 上是红的。
  `test_aicli_*`、`contract/`、`live/` 与方言无关的照常跑。若某个测试确实依赖 PG（例如断言 PG 错误码），在测试里按方言选预期值并在此记录原因——
  不允许 `skip`。
- [ ] **Step 5: 两个方言都全绿**：PG `uv run pytest` 与 SQLite 各跑一次，记录通过数（应相同，现为 456）
- [ ] **Step 6: 提出提交** `feat(storage): bootstrap SQLite with create_all + stamp; tests run on both dialects`

### Task 7: CI 两个方言

**Files:**
- Modify: `.github/workflows/ci.yml:8-45`

- [ ] **Step 1:** 不用 matrix（job 级的 `services` 会在每一格都启动 Postgres）。新增一个独立 job `backend-sqlite`：
  - 不声明 `services`；
  - `BANYAN_TEST_DATABASE_URL=sqlite+aiosqlite:///unused`；
  - 步骤与现有 backend job 相同（`uv sync --locked`、`pytest -v`），lint / mypy 只在现有 job 跑一次。

  现有 backend job 不动，只加一步 `uv run banyan migrate && uv run alembic check`（结构无漂移）。contract job 与 frontend job 不改。
- [ ] **Step 2:** 推到分支，确认两格都绿（需 owner 同意推送）；或本地用 `act` 跑不了时，在 PR 上看结果
- [ ] **Step 3: 提出提交** `ci: run the backend suite on PostgreSQL and SQLite`

### Task 8: C1 收尾

- [ ] `/simplify` 于 C1 全部 diff；复跑两个方言的全套、`ruff check`、`ruff format --check`、`mypy`、`lint-imports`；前端 `pnpm typecheck && pnpm test`（不该受影响）
- [ ] Codex review（`CLAUDE.md` 的命令，`git diff <C1 之前的提交>`），逐条分诊；涉及 §4 的修复再跑一次 Codex
- [ ] 设计文档：新增 §14（client 版，取自 spec）、§12 加 C0–C4 与 C1 勾选和收尾记录、`AGENTS.md` 规则 1 按 spec §6 改写；项目 KB 记 owner 决策
  （client 版 = zip 解压即用、独立可执行文件、Claude / Codex / Gemini、无 DeepSeek、三平台）与本阶段的经验（kb-maintain）
- [ ] 报告检查输出，提出提交，等待

---

## 计划评审记录（Codex，2026-12-01）

已采纳（计划已改）：
- 两个方言的迁移路径：`SQLITE_BASELINE`、`0010` 只在 PG 上执行、测试"baseline 之后的迁移能在 SQLite 上跑"（第 1、10 条）。
- 部分唯一索引测试覆盖全部四个（第 3 条）。
- 打包 spike 覆盖资源、建库、前端、子进程、包内 SQLite；四个产物放到 C4 验收（第 4、12 条）。
- 测试基础设施按方言分开；`test_app.py` 的 `to_regclass` 改成可移植写法（第 5 条）。
- `func.now()` 先列清单再逐个归类（第 7、15 条）。
- 清扫里的 JSONB `||`（第 8 条，属遗漏）。
- 测试里的 `now()`、`interval`（第 9 条）。
- CI 拆成独立的 SQLite job（第 11 条）。
- 搜索遗漏用的 grep 范围扩大到测试（第 13 条）。
- lite-aicli 的 Host 检查（第 14 条）。

驳回：
- **第 2 条前半**（"没有 cap 时 claim 会被并发取走"）：`claim` 先读、再用 compare-and-set 更新（`queue.py:131-140`），两个并发 claim
  只有一条 UPDATE 能匹配上。锁只负责 cap 的"数完再取"。跨进程的情况由 C3 强制单进程解决，不在 SQLite 里另做行锁。
- **第 6 条**（"`create_all + stamp` 会掩盖漂移"）：SQLite 直接从模型元数据建表，与元数据一致是构造上保证的；迁移与元数据之间的漂移由
  PG 上的 `alembic check` 把关（计划里就是这样写的）。
- **第 14 条后半**（"C0 要覆盖完整的启动 / 关闭生命周期"）：这属于 C3 的 app 级测试；C0 只回答"能不能做"。
