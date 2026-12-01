# Client 版 C2（本地 Markdown 知识库）实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新建 `banyan.knowledge.local.LocalKnowledge`，实现现有的 `StewardClient` Protocol，用本地 Markdown 文件存知识和记忆、用 SQLite FTS5
trigram 做检索。配置 `BANYAN_KNOWLEDGE_DIR` 后由它代替 steward，ask pipeline、任务、记忆页的代码不改。

**Architecture:** Markdown 文件是唯一的数据源，SQLite 索引是派生物（删了能重建）。所有阻塞 I/O 放进 `asyncio.to_thread`，写操作由进程内锁串行。
幂等靠索引里的一张 replies 表，与 steward 的 Idempotency-Key 语义一致。行为由一套同时跑在 `FakeSteward` 与 `LocalKnowledge` 上的契约测试
钉住，再加本地特有的测试（中文、手改文件、坏文件、过期）。

**Tech Stack:** Python 3.12 标准库 `sqlite3`（FTS5 trigram，C0 已验证）、PyYAML（已是依赖）、pytest。

**Spec:** `docs/superpowers/specs/2026-12-01-client-edition-design.md` §4 D2、D5，§6；设计 `docs/banyan-design.md` §8、§14。

## Global Constraints

- 不 import `lite_rag`、`lite_mem`、`mem0`，不写向量（AGENTS 规则 1 改写后仍成立）。
- `banyan.knowledge` 与 `banyan.steward` 同层（import-linter 第 4 层），不 import FastAPI / Starlette，不 import `llm_steward_client`。
- 请求路径里没有阻塞 I/O（backend AGENTS 规则 2）：文件与 SQLite 操作走 `asyncio.to_thread`。
- id 一律 `banyan.ids.uuid7()` 的字符串（API 路径里记忆与卡片 id 是 UUID）。
- 文件写入：同目录临时文件 + `os.replace`；全部显式 `encoding="utf-8"`、`newline="\n"`。
- 两种形态不混搭：`knowledge_dir` 与 `steward_url` 同时设置是启动错误。
- 测试不碰真实 LLM / steward / 网络（规则 8）。代码、注释、提交信息用英文。
- 提交前要 owner 同意（全局规则）；"提出提交"步骤只是提出。

## Review Focus

1. **用户在编辑器里开着文件**（Windows 上替换会 `PermissionError`）：写入重试几次后报 `StewardUnavailable`，任务退避重试，不丢数据。→ Task 3。
2. **用户手改或新建的文件**：没有 frontmatter 的新文件被收录并补写 id；frontmatter 写坏的跳过，`health()` 报 `degraded`，其余照常检索。→ Task 4。
3. **一句话的中文问题**：整句 MATCH 不会命中任何条目，必须拆成 trigram 再 OR，2 个字的词走 LIKE。→ Task 2 / Task 4。
4. **索引文件被删或损坏**：下次使用时从 Markdown 重建，不报错。→ Task 4。
5. **知识目录在 OneDrive / iCloud 同步盘里，两台机器同时写**：v1 不处理（单进程、单机），在 C3 的启动说明里提示。只记录，不测。

---

### Task 1: 规则与装配骨架

**Files:**
- Modify: `AGENTS.md`（规则 1、规则 2 按 spec §6 改写；Current stage 一行）、`docs/banyan-design.md`（§8 开头加一段"client 版的实现"，§14 删掉"随 C2 落地"那句）
- Modify: `backend/pyproject.toml`（import-linter：第 4 层加 `banyan.knowledge`；新契约 "Knowledge never talks to a memory or RAG engine"：`banyan.knowledge` 禁止 `lite_rag`、`lite_mem`、`mem0`、`llm_steward_client`；把 `banyan.knowledge` 加进"不依赖 web 框架"与"只有 banyan.llm 调模型"两个契约的 source_modules）
- Modify: `backend/src/banyan/config.py`（`knowledge_dir: Path | None = None`；与 `steward_url` 互斥的校验）、`backend/src/banyan/main.py`（`_steward_from` → `_knowledge_from`：`knowledge_dir` 时返回 `LocalKnowledge`）
- Create: `backend/src/banyan/knowledge/__init__.py`、`backend/src/banyan/knowledge/local.py`（类骨架：每个 Protocol 方法 `raise NotImplementedError`，本任务只让装配与配置可测）
- Test: `backend/tests/unit/test_knowledge_settings.py`

**Interfaces:**
- Produces: `banyan.knowledge.LocalKnowledge(root: Path)`，`async aclose()`；`Settings.knowledge_dir`。
- `main.py`：`worker_context` 里 `owned = _knowledge_from(settings)`，类型 `HttpStewardClient | LocalKnowledge | None`，两者都有 `aclose()`。

- [ ] **Step 1: 失败的测试**

```python
def test_knowledge_dir_and_steward_url_do_not_mix(tmp_path):
    with pytest.raises(ValidationError, match="knowledge_dir"):
        Settings(_env_file=None, database_url="sqlite+aiosqlite:///x", api_token="t" * 16,
                 knowledge_dir=tmp_path, steward_url="http://127.0.0.1:8600",
                 steward_api_key="k", steward_review_key="r")

async def test_the_app_uses_local_knowledge_when_a_dir_is_set(tmp_path):
    # create_app(settings with knowledge_dir=tmp_path, fakes off, roles via FakeLLM passed in)
    # -> app.state / ctx.steward is a LocalKnowledge rooted at tmp_path
```

- [ ] **Step 2: 跑，确认失败**：`uv run pytest tests/unit/test_knowledge_settings.py -v` → `knowledge_dir` 不存在
- [ ] **Step 3: 实现**（配置、装配、骨架、import-linter、AGENTS / 设计文档）
- [ ] **Step 4: 通过**；`uv run lint-imports` → 新契约 kept；`uv run mypy`
- [ ] **Step 5: 提出提交** `feat(knowledge): wire a local knowledge base behind BANYAN_KNOWLEDGE_DIR; rule 1 names both implementations`

### Task 2: 文件格式与查询构造（纯函数）

**Files:**
- Create: `backend/src/banyan/knowledge/files.py`、`backend/src/banyan/knowledge/query.py`
- Test: `backend/tests/unit/test_knowledge_files.py`、`backend/tests/unit/test_knowledge_query.py`

**Interfaces:**
- `files.Doc`（frozen dataclass）：`id: str | None`、`meta: dict[str, Any]`、`body: str`
- `files.parse(text: str) -> Doc`：以 `---\n` 开头时解析 YAML frontmatter（`yaml.safe_load`，必须是 dict，否则 `BadFile`），否则整份是正文、`meta = {}`
- `files.render(meta: dict[str, Any], body: str) -> str`：`---\n` + `yaml.safe_dump(meta, allow_unicode=True, sort_keys=False)` + `---\n\n` + body
- `files.write_atomic(path: Path, text: str, *, attempts: int = 3) -> None`：临时文件 `.<name>.tmp` + `os.replace`；`PermissionError` 时等 0.1 s 重试，用尽后抛 `OSError`
- `files.BadFile(Exception)`
- 条目 frontmatter 字段：`id`、`title`、`status`（`active|deprecated`）、`tags`（list）、`risk_level`、`created_at`（ISO）；记忆：`id`、`pinned`、`memory_type`、`created_at`、`updated_at`；卡片：`id`、`title`、`collection`、`reason`、`risk_level`、`created_at`
- `query.match_terms(question: str) -> list[str]`：小写；ASCII 词 `[a-z0-9_]{3,}` 原样；CJK 连续段（`㐀-鿿`）长度 ≥ 3 时取它的全部 3 字窗口；去重，保持顺序，最多 64 个
- `query.like_terms(question: str) -> list[str]`：长度恰为 2 的 CJK 段
- `query.fts_expression(terms: list[str]) -> str | None`：每个词加双引号（内部 `"` 双写），用 ` OR ` 连接；空列表 → `None`

- [ ] **Step 1: 失败的测试**（节选）

```python
def test_a_chinese_question_becomes_trigrams():
    assert query.match_terms("TCP 三次握手为何不是两次？") == [
        "tcp", "三次握", "次握手", "握手为", "手为何", "为何不", "何不是", "不是两", "是两次"]

def test_two_char_words_fall_back_to_like():
    assert query.like_terms("握手 是什么") == ["握手"]

def test_quotes_are_escaped():
    assert query.fts_expression(['say"hi']) == '"say""hi"'

def test_round_trip_keeps_unicode_and_order():
    text = files.render({"id": "a", "title": "三次握手", "tags": ["node:1"]}, "正文\n")
    doc = files.parse(text)
    assert (doc.id, doc.meta["title"], doc.body) == ("a", "三次握手", "正文\n")
    assert "三次握手" in text  # allow_unicode, not \u escapes

def test_frontmatter_that_is_not_a_mapping_is_a_bad_file():
    with pytest.raises(files.BadFile):
        files.parse("---\n- a\n- b\n---\nbody")

def test_write_atomic_retries_a_locked_target(tmp_path, monkeypatch):
    # os.replace raises PermissionError twice, then works -> file has the new text
    # raises three times -> OSError, old file untouched, no .tmp left behind
```

- [ ] **Step 2–4:** 红 → 实现 → 绿（`uv run pytest tests/unit/test_knowledge_files.py tests/unit/test_knowledge_query.py -v`）
- [ ] **Step 5: 提出提交** `feat(knowledge): Markdown frontmatter files and FTS5 trigram query terms`

### Task 3: 索引与条目（写、检索、反馈、废弃）

**Files:**
- Create: `backend/src/banyan/knowledge/index.py`
- Modify: `backend/src/banyan/knowledge/local.py`（`health`、`ensure_collection`、`create_entry`、`retrieve`、`feedback`、`deprecate_entry`）
- Test: `backend/tests/unit/test_knowledge_contract.py`（共享契约，参数化 `FakeSteward()` 与 `LocalKnowledge(tmp_path)`）、`backend/tests/unit/test_local_knowledge.py`（本地特有）

**Interfaces:**
- 目录：`<root>/topic-<uuid>/<entry_id>.md`（目录名就是 collection 名与 id），`<root>/_candidates/<id>.md`，`<root>/_memory/<id>.md`；以 `.` 或 `_` 开头的目录不是 collection
- 索引文件：`<root>/.banyan-index.sqlite`（C3 可能移到数据目录）
- `index.Index(path: Path)`：表 `entries(id PK, collection, path, title, status, tags JSON, valid_to TEXT NULL, mtime_ns, size)`、FTS5 表 `entries_fts(id UNINDEXED, title, body, tokenize='trigram')`、`replies(key PK, value JSON)`、`feedback(id PK, helpful INT, unhelpful INT)`、`broken(path PK, error)`；同步方法，由 `LocalKnowledge` 放进线程
- `LocalKnowledge` 持有一个 `asyncio.Lock`（写串行）；每次 `retrieve` 前做增量同步（Task 4），本任务先只认自己写的文件
- 语义（契约测试钉住，两种实现一致）：
  - `ensure_collection(name)` 返回 `name`；名字须匹配 `^[a-z0-9][a-z0-9-]*$`，否则 `StewardRejected(400)`
  - `create_entry`：`risk_level == "high"` → 写 `_candidates/`，返回 `ProposedEntry(None, candidate_id)`；否则写条目，返回 `ProposedEntry(entry_id, None)`；同一 `idempotency_key` 重放第一次的答复，不写第二份
  - `retrieve`：collection 按名字匹配，未知名字忽略；`tags` 全部要求（AND）；只返回 `status == active` 且未过期（`valid_to:` 标签早于现在）的条目；`top_k` 截断；`kind == "entry"`；`score` 越大越相关，落在 `(0, 1]`；`retrieval_id` 新的 uuid7；`context = None`
  - 没有可用检索词（`match_terms` 与 `like_terms` 都为空）→ 空结果，不报错
  - `feedback`：同一 key 只记一次
  - `deprecate_entry`：改 frontmatter `status: deprecated`；未知 id → no-op（spec D2："已删除的文件 → no-op，不算错误"；`FakeSteward` 是 404，契约测试对这一条不比较，各自测）
  - 文件系统错误（`OSError`）→ `StewardUnavailable`（任务退避重试）；输入错误 → `StewardRejected(400)`

- [ ] **Step 1: 失败的契约测试**（参数化 fixture `kb`，节选）

```python
async def test_an_entry_is_retrieved_from_its_collection_only(kb):
    a = await kb.ensure_collection("topic-a", review_policy=POLICY, idempotency_key="c1")
    b = await kb.ensure_collection("topic-b", review_policy=POLICY, idempotency_key="c2")
    await kb.create_entry(a, title="Kubernetes Service", content="stable virtual IP for pods",
                          tags=["node:n1"], risk_level="low", idempotency_key="e1")
    found = await kb.retrieve("kubernetes service", user_id=USER, collections=["topic-a"])
    assert [i.title for i in found.items] == ["Kubernetes Service"]
    assert (await kb.retrieve("kubernetes service", user_id=USER, collections=["topic-b"])).items == []

async def test_tags_are_all_required(kb): ...           # ["node:n1"] hits, ["node:n1","x"] misses
async def test_a_deprecated_entry_is_not_retrieved(kb): ...
async def test_high_risk_waits_as_a_candidate(kb): ...  # ProposedEntry(None, id); not retrieved
async def test_a_replayed_key_writes_once(kb): ...      # same reply; one entry retrieved
async def test_feedback_replay_counts_once(kb): ...
```

本地特有（`test_local_knowledge.py`）：

```python
async def test_a_chinese_question_finds_the_entry(tmp_path):
    # entry "TCP 三次握手为何不是两次" -> retrieve("为什么 TCP 要三次握手？") top-1 is it
async def test_an_expired_web_entry_is_not_retrieved(tmp_path):
    # tags ["valid_to:2020-01-01"] -> not retrieved; ["valid_to:2999-01-01"] -> retrieved
async def test_the_entry_is_a_readable_markdown_file(tmp_path):
    # <root>/topic-a/<entry_id>.md exists; parse() gives title, tags, status active, body == content
async def test_a_locked_file_makes_the_write_retryable(tmp_path, monkeypatch):
    # os.replace always PermissionError -> StewardUnavailable; nothing half-written
async def test_deprecating_an_unknown_entry_is_a_no_op(tmp_path): ...
async def test_a_bad_collection_name_is_rejected(tmp_path): ...  # "../x" -> StewardRejected(400)
```

- [ ] **Step 2: 跑，确认失败**（Local 那半边 `NotImplementedError`；Fake 那半边应当已绿——它是契约的参照）
- [ ] **Step 3: 实现** `index.py` 与 `local.py` 的条目方法
- [ ] **Step 4: 通过**：`uv run pytest tests/unit/test_knowledge_contract.py tests/unit/test_local_knowledge.py -v`
- [ ] **Step 5: 提出提交** `feat(knowledge): local entries — write, retrieve with FTS5 trigram, feedback, deprecate`

### Task 4: 与磁盘同步（手改、新建、删除、坏文件、重建）

**Files:**
- Modify: `backend/src/banyan/knowledge/index.py`（`sync(root) -> SyncReport`）、`local.py`（`retrieve` 前同步；`health`）
- Test: `backend/tests/unit/test_local_knowledge.py`（追加）

**Interfaces:**
- `Index.sync(root: Path) -> SyncReport`（`added`、`updated`、`removed`、`broken: list[str]`）：遍历 collection 目录下的 `*.md`，按 `(path, mtime_ns, size)` 判断变化；变化的重新解析并更新 `entries` / `entries_fts`；磁盘上已没有的从索引删除；坏文件记进 `broken`，跳过
- 没有 frontmatter（或没有 `id`）的新文件：收录为该目录的条目，标题取第一个 `# ` 标题，否则取文件名；生成 id 并**补写** frontmatter（只补这一次，正文原样保留）
- `LocalKnowledge.retrieve` 前同步，同一进程内最多每 `rescan_s`（默认 2.0 秒，构造参数）一次；自己的写入直接更新索引，不等扫描
- 索引文件打不开或 schema 不对（`sqlite3.DatabaseError`）→ 删除并从 Markdown 重建
- `health()`：目录不可写 → `"error"`；`broken` 非空 → `"degraded"`；否则 `"ok"`

- [ ] **Step 1: 失败的测试**

```python
async def test_a_hand_edited_entry_is_found_by_its_new_words(tmp_path): ...
async def test_a_new_file_without_frontmatter_is_adopted_once(tmp_path):
    # write topic-a/notes.md "# 布隆过滤器\n可能误判存在，但不会漏判" -> retrieve("布隆过滤器") hits it,
    # file now starts with frontmatter holding an id; body unchanged; a second sync keeps the same id
async def test_a_broken_file_is_skipped_and_reported(tmp_path):
    # topic-a/bad.md with "---\n: [\n---\n" -> other entries still retrieved; health() == "degraded"
async def test_a_deleted_file_leaves_the_index(tmp_path): ...
async def test_a_deleted_index_is_rebuilt_from_the_files(tmp_path): ...
async def test_a_corrupt_index_is_rebuilt(tmp_path):  # write garbage bytes to .banyan-index.sqlite
```

- [ ] **Step 2–4:** 红 → 实现 → 绿
- [ ] **Step 5: 提出提交** `feat(knowledge): keep the index in step with files edited, added or deleted by hand`

### Task 5: 记忆与卡片

**Files:**
- Modify: `backend/src/banyan/knowledge/local.py`（`submit_episode`、`list_memories`、`set_memory_pinned`、`delete_memory`、`list_candidates`、`decide_candidate`；`retrieve` 的 `include_memory`）
- Test: `test_knowledge_contract.py`、`test_local_knowledge.py`（追加）

**Interfaces / 语义：**
- `submit_episode`：不抽取（spec D5-A），返回 uuid7，同 key 重放同一 id
- 记忆文件 `_memory/<id>.md`，正文是记忆内容；`list_memories` 新的在前、按 `_page` 一样的 keyset 分页（cursor 是上一页最后一个 id）
- `retrieve(include_memory=True)`：置顶记忆总是在最前（owner 决定"always apply"），未置顶的按 FTS 命中；`include_memory=False` 不带记忆
- `delete_memory`：删文件，索引记墓碑；未知 → `StewardRejected(404)`，已删 → `StewardRejected(409)`（与 `FakeSteward` 一致，记忆页依赖这两个码）
- `decide_candidate(accept=True)`：卡片移到 `collection` 目录成为条目（id 不变，`status: active`），`accept=False` 删文件；都记决定；未知 404，已决定 409
- 契约测试（两种实现）：置顶/取消置顶、删除 404/409、卡片 404/409、分页

- [ ] **Step 1–4:** 红 → 实现 → 绿（`FakeSteward` 那半边先绿；它的 episode 会生成记忆、本地不会——契约测试只比较两者都承诺的行为，"episode 生成记忆"不在契约里）
- [ ] **Step 5: 提出提交** `feat(knowledge): local memories (manual, pinned) and KB cards`

### Task 6: 手动新增与编辑记忆（API）

**Files:**
- Modify: `backend/src/banyan/steward/client.py`（新 Protocol `MemoryEditor`：`add_memory(user_id, content, *, pinned: bool = False, idempotency_key) -> Memory`、`update_memory(memory_id, content, *, idempotency_key) -> Memory`）、`knowledge/local.py`（实现它）、`steward/fake.py`（`FakeSteward` 也实现，便于测试与 `BANYAN_FAKES`）
- Modify: `backend/src/banyan/api/v1/memory.py`：`POST /v1/memory`（201，body `{content, pinned?}`）；`PATCH /v1/memory/{id}` 的 body 变成 `{pinned?: bool, content?: str}`（至少一个）；steward 不支持编辑（不是 `MemoryEditor`）时，带 `content` 的请求与 POST 回 404 problem `not_supported`
- Modify: `backend/src/banyan/services/memory.py`
- Regenerate: `frontend/openapi.json`（`uv run banyan openapi > ../frontend/openapi.json`），前端生成的 client 由 C3 使用；本任务不改前端页面
- Test: `backend/tests/integration/test_memory_api.py`（追加）

**Interfaces:**
- 路径沿用现有的单数 `/v1/memory`（spec 草稿写的是 `/v1/memories`；以现有路由为准，spec 同步改）
- `content` 去首尾空白后 1–2000 字符，否则 422

- [ ] **Step 1: 失败的测试**

```python
async def test_a_memory_can_be_added_and_edited_on_local_knowledge(api_local): 
    created = await api_local.post("/v1/memory", json={"content": "我偏好先看例子", "pinned": True})
    assert created.status_code == 201 and created.json()["pinned"] is True
    edited = await api_local.patch(f"/v1/memory/{created.json()['id']}", json={"content": "先例子后原理"})
    assert edited.json()["content"] == "先例子后原理"
    listed = (await api_local.get("/v1/memory")).json()["items"]
    assert [m["content"] for m in listed] == ["先例子后原理"]

async def test_editing_is_not_supported_on_a_steward_without_it(api):
    # a StewardClient that is not a MemoryEditor -> POST 404 code not_supported; PATCH {pinned} still 200
```

（`api_local`：新 fixture，`client_for(..., steward=LocalKnowledge(tmp_path))`。）

- [ ] **Step 2–4:** 红 → 实现 → 绿；`uv run banyan openapi > ../frontend/openapi.json`；后端 openapi 漂移测试通过；`cd ../frontend && pnpm gen:api && pnpm typecheck`
- [ ] **Step 5: 提出提交** `feat(api): add and edit memories where the knowledge backend supports it`

### Task 7: 端到端：知识库优先在本地跑通

**Files:**
- Create: `backend/tests/integration/test_local_kb_first.py`

- [ ] **Step 1: 测试**（参照 `tests/contract/test_kb_first_e2e.py` 的流程，但用 `LocalKnowledge(tmp_path)` 与 `FakeLLM`，不需要 marker）：
  1. 建主题与节点，第一次提问：没有知识 → 路径走模型（`source == "llm"`），提交后入队 `kb_propose`
  2. 跑 worker 的 `kb_propose`（`run_one`）→ `topic-<id>/` 下出现一个 `.md`，frontmatter 带 `author:ai` 与 `node:<id>` 标签
  3. 用中文换一种说法再问同一件事，`judge.sufficiency` 脚本给"足够" → 路径走 KB（`source == "kb"`），引用的 `cited_entry_ids` 等于第 2 步文件的 id
  4. 对这条回答点"错了"反馈 → 跑 `kb_feedback` → 本地反馈计数 unhelpful == 1
- [ ] **Step 2:** 跑：两种数据库都跑（`BANYAN_TEST_DATABASE_URL` 取 PG 与 SQLite 各一次）
- [ ] **Step 3: 提出提交** `test: knowledge-base-first answering on the local Markdown knowledge base`

### Task 8: C2 收尾

- [ ] 全部检查：两种数据库的后端全套、ruff、format、mypy、lint-imports；前端 typecheck、test（openapi 变了）
- [ ] `/simplify`，复跑；Codex review（`CLAUDE.md` 的命令，`git diff 899225e`），逐条分诊；C2 动了 §8，修复后若改动大再跑一次 Codex
- [ ] 设计 §12 勾 C2 并写收尾记录；spec 里 `/v1/memories` 改成 `/v1/memory`；项目 KB 记经验（kb-maintain）
- [ ] 报告检查输出，提出提交与推送（PR #1 上追加，或新 PR——问 owner），等待
