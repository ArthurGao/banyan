# 导入 HTML / Markdown 文档 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 上传一个 `.html` / `.md` 文件，预览后建成一个 topic：标题层级成树，每节原文成为节点讲解（`source=imported`），可直接提问。

**Architecture:** 后端纯函数解析器 `banyan/importing/`（文件字节 → `ParsedDocument` 树，不碰数据库、不调 LLM）；服务 `services/doc_import.py` 在一个事务里建 topic、节点、main 分支与 `imported` 讲解消息；两个 multipart 接口（预览 / 导入）；前端导入对话框。

**Tech Stack:** Python 3.12 · FastAPI · SQLAlchemy 2 async · Alembic · `markdown-it-py`（已有）· `beautifulsoup4` + `markdownify`（新，纯 Python）· React 18 · TanStack Query · Vitest · Playwright。

**Spec:** `docs/superpowers/specs/2026-12-05-doc-import-design.md`（下称"spec"，§ 号指它；"设计 §" 指 `docs/banyan-design.md`）。

## Global Constraints

- 导入路径不调用任何 LLM，不写 `usage_log`，不入队 `kb_propose` / `episode_submit` / `notes_update` / `node_explain`（spec §6.5）。
- 消息：`source=imported`、`provenance=import:<html|md>:<文件名>`、`path=[{"step":"import","status":"ok","detail":{"file":…,"format":…,"sha256":…,"language":…}}]`、`citations=[]`、`status=done`（spec §6.3）。
- topic：`outline_status=confirmed`、`explain_mode=manual`；节点 `origin=outline`、`status=not_started`（spec §6）。
- `BANYAN_IMPORT_MAX_BYTES` 默认 5 MB（5_242_880）；`BANYAN_IMPORT_MAX_NODES` 默认 200（spec §5.1、§5.2）。
- 扩展名只认 `.html` `.htm` `.md` `.markdown`，其余 422（spec §5.1）。
- 层数上限取现有 `Settings.outline_max_levels`（3 或 4）。
- 双语判定的 CJK 阈值 30%（spec §5.3）。
- 两种方言（PostgreSQL、SQLite）都要通过；SQLite 迁移遵守 `migrations/env.py` 的外键规则（0012 事故）。
- 新依赖必须纯 Python（Client 版 zip 要在 macOS / Windows / Linux 跑），版本锁定。
- 代码、注释、日志、提交信息用英文；用户可见文案走 `src/i18n/zh.ts` 与 `en.ts`。
- 每个 task 结束跑：`cd backend && uv run ruff check && uv run ruff format --check && uv run mypy && uv run lint-imports`；前端 task 加 `cd frontend && pnpm typecheck && pnpm lint && pnpm test`。
- 后端测试命令：PG `BANYAN_TEST_DATABASE_URL=<.env 里的 PG URL> uv run pytest …`；SQLite `BANYAN_TEST_DATABASE_URL=sqlite+aiosqlite:///unused uv run pytest …`。
- 提交：每个 task 结束时**提议**提交（路径 + 信息）并等 owner 同意；`git add <paths>`，不用 `-A`。

## Review Focus

1. **没有标题的正文 / 只有 h1 的文档**（例如一篇只有段落的 md）：期望 422 "没有标题"，而不是建出零节点的 topic → Task 2 `test_no_headings_rejected`、`test_only_h1_rejected`。
2. **讲解很长的节**（> 3000 字符）：提问时上下文只含前 3000 字符；期望不报错、讲解页全文可见 → Task 4 `test_ask_on_imported_node_sees_explanation` 用 4000 字符正文，断言上下文以前 3000 字符开头。
3. **非 UTF-8 / 损坏的文件**（GBK 编码的 md、二进制改名 .html）：期望 422 带可读信息，不是 500 → Task 2 `test_undecodable_rejected`。
4. **标题文本为空或全是编号**（`<h2><span class="n">3</span></h2>`、`## 2.1`）：期望用 "(untitled)" 之类的占位而不是空标题触发数据库约束 → Task 2 `test_empty_heading_title_gets_placeholder`。
5. **同一文件导入两次**：期望两个独立 topic，互不影响（spec 非目标里写明不去重）→ Task 4 `test_import_twice_makes_two_topics`。

---

### Task 1: `imported` 来源（枚举 + 迁移 0013 + 设计文档）

**Files:**
- Modify: `backend/src/banyan/models/enums.py`（`Source` 加 `IMPORTED = "imported"`）
- Create: `backend/src/banyan/migrations/versions/0013_message_source_imported.py`
- Modify: `docs/banyan-design.md`（§4 `messages.source`；§5 新增 5.6；§9 两个接口；§11；§12 新增"2026-12-05 — 导入文档"一节，验收清单抄 spec §9，未勾选）
- Modify: `AGENTS.md` 规则 5（spec §7 表中原文）
- Test: `backend/tests/integration/test_park_migration.py` 旁新建 `backend/tests/integration/test_source_imported_migration.py`

**Interfaces:**
- Produces: `Source.IMPORTED`；数据库 CHECK 约束 `message_source` 接受 `'imported'`。

- [ ] **Step 1: 写失败测试** `test_imported_source_survives_downgrade_and_upgrade`：在两种方言上迁移到 0012，插入一个 topic → node → branch → assistant 消息（`source='llm'`），升到 0013，插入一条 `source='imported'` 的消息并读回；再断言有 imported 消息时降级失败；删掉后降级成功、原有的 `llm` 消息与其 topic / node / branch 行数不变；再升到 0013。沿用 `test_park_migration.py` 的建库与 alembic 调用方式。
- [ ] **Step 2: 跑测试，确认红**（`0013` 不存在）。
- [ ] **Step 3: 实现** `0013`：`revision="0013"`、`down_revision="0012"`；用 `op.batch_alter_table("messages")` 删除并重建 CHECK `message_source`，值为 `Source` 的全部值（降级时不含 `imported`）。写法同 `0011_node_depth_ceiling.py::_ceiling`。降级的 docstring 写明：存在 imported 消息时降级失败，先删除。并加 `Source.IMPORTED`。
- [ ] **Step 4: 两种方言跑该测试与 `tests/integration/test_app.py`，确认绿。**
- [ ] **Step 5: 改设计文档与 AGENTS.md**（spec §7 表）。设计 §12 新节注明 spec 路径。
- [ ] **Step 6: 后端全套检查；提议提交** `feat(messages): imported source (migration 0013); design for document import`。

### Task 2: Markdown 解析与共用的树规则

**Files:**
- Create: `backend/src/banyan/importing/__init__.py`（导出 `parse_document`、`ParsedDocument`、`Section`、`ImportWarning`、`DocumentRejected`）
- Create: `backend/src/banyan/importing/model.py`
- Create: `backend/src/banyan/importing/tree.py`（标题列表 → 树：h1 规则、跳级、超限并入、编号去除、节点数上限）
- Create: `backend/src/banyan/importing/markdown.py`
- Modify: `backend/.importlinter`（或 `pyproject.toml` 里的 import-linter 配置）：`banyan.importing` 不得导入 `banyan.models`、`banyan.services`、`banyan.storage`、`banyan.api`
- Test: `backend/tests/unit/test_import_markdown.py`、`backend/tests/unit/test_import_tree.py`

**Interfaces:**
- Produces:
  ```python
  class DocumentRejected(Exception): reason: str        # 映射为 422
  @dataclass(frozen=True) class Section: title: str; body_md: str; children: tuple[Section, ...]
  @dataclass(frozen=True) class ImportWarning: kind: Literal["image","mermaid","deep_heading","bilingual_dropped"]; count: int
  @dataclass(frozen=True) class ParsedDocument:
      title: str; goal: str | None; format: Literal["html","md"]
      language: Language; languages_found: tuple[Language, ...]
      sections: tuple[Section, ...]; warnings: tuple[ImportWarning, ...]; sha256: str
  def parse_document(data: bytes, filename: str, *, language: Language | None,
                     max_levels: int, max_bytes: int, max_nodes: int) -> ParsedDocument
  # tree.py, shared by both formats:
  @dataclass(frozen=True) class Heading: level: int; title: str; body_md: str
  def build_tree(headings: list[Heading], *, max_levels: int, max_nodes: int) -> tuple[str | None, tuple[Section, ...], int]
  # returns (title from a single h1 or None, sections, deep headings folded)
  ```
  `Language` 从 `banyan.models.enums` 导入是允许的例外吗？不是：在 `importing/model.py` 里用 `Literal["zh","en"]`，服务层再转 `Language`。**所以 `ParsedDocument.language: Literal["zh","en"]`、`languages_found: tuple[Literal["zh","en"], ...]`。**

- [ ] **Step 1: 写失败测试**（`test_import_tree.py`，直接喂 `Heading` 列表）：
  - `test_single_h1_is_title`：`[h1 "T", h2 "A", h3 "A1", h2 "B"]` → title `"T"`，sections 标题 `["A","B"]`，`A.children` 为 `["A1"]`。
  - `test_multiple_h1_become_nodes`：两个 h1 → title `None`，sections 为这两个。
  - `test_skipped_level`：`[h2 "A", h4 "x"]` → `x` 是 `A` 的子节点。
  - `test_deeper_than_max_folded`：max_levels=3，`h2>h3>h4>h5 "Deep"` → 第三层节点正文包含 `"**Deep**"`，返回折叠数 1。
  - `test_numbering_stripped`：`"2.1 三条架构规则"` → `"三条架构规则"`；`"2024 年回顾"` 不变（只去掉后跟空白、且形如 `\d+(\.\d+)*` 的前缀，`2024` 视为编号会误伤——规则：前缀中至少含一个 `.`，或为 1–2 位数字）。
  - `test_empty_heading_title_gets_placeholder`：标题去编号后为空 → `"(untitled)"`。
  - `test_too_many_nodes_rejected`：201 个 h2、max_nodes=200 → `DocumentRejected`。
  - `test_no_headings_rejected` / `test_only_h1_rejected`：→ `DocumentRejected`。
- [ ] **Step 2: 写失败测试**（`test_import_markdown.py`，走 `parse_document`）：
  - `test_md_tree_and_bodies`：`"# T\n\nintro para\n\n## A\n\ntext a\n\n```py\n# not a heading\n```\n\n## B\n"` → title `"T"`，goal `"intro para"`，`A.body_md` 含 `"# not a heading"` 且是原文切片，B 正文为空。
  - `test_front_matter_title_wins`：`"---\ntitle: FM\n---\n# H\n## A\n"` → title `"FM"`，front matter 不出现在任何正文。
  - `test_setext_heading`：`"A\n===\n\nB\n---\n"` → 识别为 h1 / h2。
  - `test_undecodable_rejected`：`b"\xff\xfe\x00"` 文件名 `x.md` → `DocumentRejected`。
  - `test_extension_rejected`：`x.pdf` → `DocumentRejected`；`test_too_large_rejected`：`max_bytes=10` → `DocumentRejected`。
  - `test_language_detected`：中文正文 → `"zh"`；英文 → `"en"`；`languages_found == ()`。
- [ ] **Step 3: 跑，确认红。**
- [ ] **Step 4: 实现** `tree.py`、`markdown.py`、`parse_document` 的格式分派（html 分支先 `raise NotImplementedError`，Task 3 补）。Markdown 用 `MarkdownIt("commonmark")` 的 token `heading_open` 及其 `map` 行号切原文；front matter 用 `^---\n.*?\n---\n` 去掉并用简单的 `title:` 行读取（不加 YAML 依赖）。goal 为第一个节点标题之前的正文段落合并成纯文本，截到 `Topic.goal` 列长（查 `models/tables.py`）。`sha256` 为原始字节的十六进制摘要。
- [ ] **Step 5: 跑，确认绿；后端检查；提议提交** `feat(importing): parse a Markdown document into an outline tree`。

### Task 3: HTML 解析（清洗、转换、双语）

**Files:**
- Create: `backend/src/banyan/importing/html.py`
- Modify: `backend/src/banyan/importing/__init__.py`（html 分派）
- Modify: `backend/pyproject.toml`（`beautifulsoup4==<当前最新>`、`markdownify==<当前最新>`；先用 context7 查两者当前版本与 `markdownify` 的表格 / 自定义 converter API）
- Create: `backend/tests/fixtures/import/handbook_sample.html`（从 owner 的《llm-steward 学习手册》裁剪：`<title>`、`nav.toc`、`header.doc-head`（含 `.hb` 表格与 `p.lede.zh` / `p.lede.en`）、h1（双语 span）、h2 #1 带双语段落与 `div.note`、h2 #2 带 `pre.mermaid` 与两个 h3（其中一个含表格）、一个 `<script>`、一个 `<img alt="arch">`、一个 `<a href="javascript:x">`）
- Test: `backend/tests/unit/test_import_html.py`

**Interfaces:**
- Consumes: Task 2 的 `Heading`、`build_tree`、`ParsedDocument`、`DocumentRejected`。
- Produces: `parse_html(text: str, *, language: Literal["zh","en"] | None) -> tuple[str | None, list[Heading], str | None, tuple[Literal["zh","en"], ...], dict[str, int]]`（`<title>`、标题列表、goal、languages_found、警告计数），由 `parse_document` 调用。

- [ ] **Step 1: 写失败测试**（全部对 fixture 或内联小片段断言具体值）：
  - `test_handbook_tree`：fixture、language=None → title `"llm-steward 学习手册"`（默认 zh），sections 标题 `["它是什么，解决什么问题", "总体架构：治理层 + adapter"]`，第二个的 children 标题为两个 h3 的中文文本；`languages_found == ("zh","en")`。
  - `test_bilingual_keeps_chosen`：language="en" → title `"llm-steward Field Guide"`，第一节正文不含任何 CJK 字符；language="zh" → 正文不含 fixture 里的英文句子。
  - `test_goal_from_lede_paragraphs_only`：goal 等于 `p.lede.zh` 的文本，不含 `.hb` 里的 `"Project"` / `"2026-11-12"`。
  - `test_dangerous_content_removed`：所有正文里没有 `<script`、`onclick`、`javascript:`、`<`（结果不含原始 HTML 标签：断言 `re.search(r"<[a-zA-Z/]", body) is None`，代码块除外——fixture 的代码块不含 `<`）。
  - `test_mermaid_kept_as_code`：第二节正文含 `` "```mermaid\nflowchart TB" ``；警告含 `("mermaid", 1)`。
  - `test_table_to_gfm`：h3 正文含 `"| profile |"` 与一行 `"| --- |"` 形式的分隔线。
  - `test_image_placeholder`：正文含 `"[图片：arch]"`；警告 `("image", 1)`。
  - `test_class_substring_is_not_bilingual`：只有 `class="content hidden"` 的文档 → `languages_found == ()`。
  - `test_section_number_span_removed`：h2 的 `<span class="n">1</span>` 不出现在标题里。
  - `test_charset_meta`：`<meta charset="gbk">` + GBK 字节 → 正确解出中文标题。
- [ ] **Step 2: 跑，确认红。**
- [ ] **Step 3: 实现** `html.py`：`BeautifulSoup(text, "html.parser")`；按 spec §5.4 删除标签；双语时删除另一语言的元素（判定：同时存在 class token 恰为 `zh` 与恰为 `en` 的元素，按 token 不按子串）；去掉 `.n` span；按文档顺序遍历 `h1`–`h6`，每个标题与下一个标题之间的兄弟节点（跨嵌套容器时按 `soup.descendants` 顺序收集顶层块）转 Markdown（`markdownify` 子类：`img` → 占位、`a` 只留安全 scheme、`pre.mermaid` → mermaid 围栏、其余未知标签取文本）。编码：先找 `<meta charset>`，再 UTF-8，失败 → `DocumentRejected`。
- [ ] **Step 4: 跑，确认绿；`uv lock` 后后端检查；提议提交** `feat(importing): parse an HTML document, cleaned, one language`。

### Task 4: 导入服务与接口；导入讲解的行为

**Files:**
- Modify: `backend/src/banyan/services/topics.py`：把 `create_topic` 拆出 `add_topic(s, *, …) -> Topic`（同参数，`flush` 不 `commit`，含 `collection_ensure` 任务）；`create_topic` 调它再 `commit`。
- Create: `backend/src/banyan/services/doc_import.py`
- Modify: `backend/src/banyan/config.py`（`import_max_bytes: int = 5_242_880`、`import_max_nodes: int = 200`，环境变量 `BANYAN_IMPORT_MAX_BYTES` / `BANYAN_IMPORT_MAX_NODES`）
- Create: `backend/src/banyan/api/v1/imports.py`；Modify: `backend/src/banyan/api/v1/__init__.py`（挂路由）、`backend/src/banyan/api/schemas.py`（`DocumentPreview`、`PreviewNode`、`PreviewWarning`）
- Modify: `backend/src/banyan/services/feedback.py::record_feedback`：`message.source == Source.IMPORTED` → `raise Unprocessable("an imported explanation takes no feedback")`
- Modify: `backend/src/banyan/errors.py` 或 API 错误映射：`DocumentRejected` → 422（在 `api/v1/imports.py` 里捕获转 `Unprocessable` 即可，不改全局映射）
- Modify: `backend/src/banyan/pipeline/sources.py`（`SourceKind` 加 `"imported"`）、`backend/src/banyan/services/notes.py::_material`（讲解的 `SourceText.kind` = `"imported"` 当 `explained.source == Source.IMPORTED`，否则仍为 `"kb"`）——owner 2026-12-05 选信任级别 A，提问上下文不变
- Test: `backend/tests/integration/test_doc_import.py`

**Interfaces:**
- Consumes: Task 2/3 的 `parse_document`、`ParsedDocument`、`Section`；`topics.add_topic`；Task 1 的 `Source.IMPORTED`。
- Produces:
  ```python
  # services/doc_import.py
  async def import_document(s: AsyncSession, doc: ParsedDocument, *, filename: str,
                            title: str | None, project_id: uuid.UUID | None) -> Topic   # commits
  # api
  POST /v1/imports/document/preview  multipart: file, language? -> DocumentPreview
  POST /v1/imports/document          multipart: file, language?, title?, project_id? -> TopicDetail (same as GET /v1/topics/{id})
  DocumentPreview = {title, goal, format, languages_found: list[str], language,
                     nodes: list[PreviewNode{title, depth, chars, has_body, children}],
                     warnings: list[PreviewWarning{kind, count}]}
  ```

- [ ] **Step 1: 写失败测试**（`test_doc_import.py`，用 API client fixture，两种方言）：
  - `test_preview_writes_nothing`：上传 Task 3 fixture → 200，`nodes` 标题与 Task 3 一致，`languages_found == ["zh","en"]`；topics 表行数不变。
  - `test_import_builds_topic`：导入 → topic `outline_status=="confirmed"`、`explain_mode=="manual"`、`language=="zh"`；节点按先序 depth `[0,0,1,1]`、position 连续；有正文的节点各有一个 main 分支与一条消息：`source=="imported"`、`provenance=="import:html:handbook_sample.html"`、`path[0]["detail"]["sha256"]` 等于文件摘要、`citations==[]`；无正文的节点没有分支。
  - `test_import_enqueues_only_collection_ensure`：jobs 表只有一行 `collection_ensure`；`usage_log` 无新行。
  - `test_import_title_and_project`：`title="X"`、已存在的 project → topic 标题 `"X"`、`project_id` 匹配；不存在的 project → 422，topics 表行数不变（事务回滚）。
  - `test_rejections_are_422`：`.pdf`、无标题 md、超过 `BANYAN_IMPORT_MAX_BYTES`（设置覆盖为 10）→ 422，正文含原因。
  - `test_feedback_on_imported_is_422`：对导入消息 `POST /v1/messages/{id}/feedback {"feedback":"good"}` → 422；该消息 `feedback` 仍为 `none`，jobs 无 `notes_update`。
  - `test_ask_on_imported_node_sees_explanation`：导入一个正文 4000 字符的 md 节点，在该节点提问（沿用 `test_answers_api.py` 的提问与 `FakeLLM` 断言方式）→ FakeLLM 收到的输入里 `explanation` 等于正文前 3000 字符。
  - `test_import_twice_makes_two_topics`。
  - `test_notes_label_imported_explanation`：在导入节点上关闭一个问题支线并跑 `notes_update`（沿用 `test_notes.py` 的 FakeLLM 方式）→ FakeLLM 收到的输入里讲解所在的 `<source-…>` 标签 `kind="imported"`，不是 `kind="kb"`。
- [ ] **Step 2: 跑，确认红。**
- [ ] **Step 3: 实现** `add_topic` 拆分（`create_topic` 行为不变，现有测试照旧绿）；`import_document`：`add_topic(level=Level.BEGINNER, instructions=None, language=Language(doc.language), goal=doc.goal, title=title or doc.title or <filename stem>)` → 先序遍历建 `Node`（`depth`、`position`、`parent_id`）→ 有正文的建 `Branch(kind=MAIN, title=node.title)` 与 `Message`（Global Constraints 的字段）→ 设 `outline_status`、`explain_mode` → 一次 `commit`。接口读上传字节时按 `settings.import_max_bytes + 1` 截读，超过即 422（不把大文件读进内存）。
- [ ] **Step 4: 两种方言跑新测试 + 全套，确认绿；后端检查。**
- [ ] **Step 5: `cd frontend && pnpm gen:api`，确认生成代码里有两个新接口与 `Source` 含 `imported`；`pnpm typecheck`（`SourceBadge` 的 `VARIANT` 会因缺 `imported` 报错——这是 Task 5 的入口，此处先加 `imported: 'quiet'` 让类型过）。提议提交** `feat(import): import a document as a topic (preview and import endpoints)`。

### Task 5: 前端导入对话框与导入讲解的展示

**Files:**
- Modify: `frontend/src/api/http.ts`：`requestForm<T>(path: string, form: FormData): Promise<T>`（POST，不设 `Content-Type`，带 token 头，错误处理同 `request`）
- Modify: `frontend/src/api/endpoints.ts`：`previewDocument(file: File, language?: 'zh'|'en')`、`importDocument(file: File, opts: {language?, title?, projectId?})`
- Create: `frontend/src/features/topics/ImportDocumentDialog.tsx`、`ImportDocumentDialog.test.tsx`
- Modify: `frontend/src/features/topics/TopicsPage.tsx`（"新建主题"旁加"导入文档"按钮；project 菜单里同样加，带 `projectId`）
- Modify: `frontend/src/components/SourceBadge.tsx`（`imported` → `quiet` 变体，文字 `导入 · <文件名>`：文件名取 `message.path[0].detail.file`，组件加可选 `file` prop）
- Modify: `frontend/src/features/message/AssistantMessage.tsx`（`source === 'imported'` 时不渲染 `FeedbackBar`，传文件名给 `SourceBadge`）
- Modify: `frontend/src/i18n/zh.ts`、`en.ts`
- Test: `ImportDocumentDialog.test.tsx`、`AssistantMessage` 现有测试文件旁加用例

**Interfaces:**
- Consumes: Task 4 的两个接口与生成的类型 `DocumentPreview`。
- Produces: `ImportDocumentDialog({ open, onOpenChange, projectId })`，成功后 `navigate('/topics/<id>/nodes/<第一个节点 id>')` 并使 topics 查询失效。

- [ ] **Step 1: 写失败测试**（Vitest + 现有 mock fetch 方式）：
  - `ImportDocumentDialog`：选文件后调用 preview，渲染树（断言出现两个 h2 标题与一个 h3 标题、缩进层级 `data-depth`）；`languages_found` 有两项时出现语言切换，切到 English 再调 preview 带 `language=en`；警告文案显示 `Mermaid 1`、`图片 1`；点"导入"以 FormData 调 import（断言字段 `file`、`language`、`title`、`project_id`）并跳转到第一个节点；接口 422 时显示服务器给的原因、对话框不关。
  - `AssistantMessage`：`source='imported'`、`path=[{step:'import', status:'ok', detail:{file:'a.html'}}]` → 有 `data-source="imported"` 的徽章，文字含 `a.html`；没有 "good" 反馈按钮。
- [ ] **Step 2: 跑，确认红。**
- [ ] **Step 3: 实现。** 对话框用现有 shadcn `Dialog`（同 `NewTopicDialog.tsx` 的结构与移动端写法）；文件 input `accept=".html,.htm,.md,.markdown"`；树用缩进列表，节点旁显示字数，无正文的标"（无正文，打开时生成）"；不用原生 alert / confirm。
- [ ] **Step 4: 跑，确认绿；`pnpm typecheck && pnpm lint && pnpm test && pnpm build`。提议提交** `feat(frontend): import a document from the topics page`。

### Task 6: e2e、真实文件验收、阶段收尾

**Files:**
- Modify: `frontend/e2e/flows.spec.ts`（新用例）
- Create: `frontend/e2e/fixtures/handbook_sample.html`（复制 Task 3 的 fixture）
- Modify: `docs/banyan-design.md` §12（勾选、收尾记录）

- [ ] **Step 1: e2e 用例** "导入文档 → 预览 → 导入 → 左侧树 → 提问"：三个视口；断言左侧树出现两个 h2 节点与 h3 节点的编号标题（`1`、`2`、`2.1`），第一个节点页显示原文段落与 `导入 · handbook_sample.html` 徽章、没有反馈按钮；在该节点提问并看到回答（e2e 后端用 FakeLLM，沿用现有 e2e 的启动方式）。先跑确认红（功能前的提交上），再在当前代码上绿。
- [ ] **Step 2: 真实文件**：owner 在浏览器里把 `https://claude.ai/artifact/YZK7E3NEsdzKG2zCszfm2H` 另存为 HTML（或代理用 artifact 工具读出完整 HTML 存到 scratchpad），在本机 dev 环境导入；截图左侧树与第 2 节节点页（桌面与手机视口）；核对 14 个 h2 都在、无中英重复、Mermaid 为代码块。
- [ ] **Step 3: 收尾**（`CLAUDE.md` Stage close-out 1–6）：`/simplify` → 全部检查 → Codex review（`codex exec -s read-only …`，基线为 Task 1 之前的提交）→ 逐条判定 → 修复（先红后绿）→ 再跑全部检查与 spec §9 验收 → 勾选设计 §12、写收尾记录、KB 记录（`kb-maintain`）→ 提议提交并等待。
