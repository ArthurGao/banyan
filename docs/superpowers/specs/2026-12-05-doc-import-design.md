# 导入 HTML / Markdown 文档：按标题建成学习树

> 状态：**草稿，待 owner 审批**（2026-12-05）。审批后并入 `docs/banyan-design.md`（§4、§5、§9、§11 按本文 §7 修改，
> §12 加一节），并按 §7 修改 `AGENTS.md` 规则 5。标 **[owner]** 的是 owner 在对话里定的；标 **[agent]** 的是代理的选择，
> 审批本文即确认。

## 1. 意图

owner 手里有写好的学习材料，例如 claude.ai 上的 artifact《llm-steward 学习手册》（一份 HTML，14 个 `<h2>` 章节，
下面有 `<h3>` 小节）。owner 想把这样一份 HTML 或 Markdown 文件**导入成一个 topic**：按 h2 / h3 在左侧建成树，
然后像其他 topic 一样在节点上继续学习、提问。 **[owner]**

```
llm-steward 学习手册                    ← <h1>，topic 标题
├─ 1 它是什么，解决什么问题             ← <h2>，第一层节点；讲解 = 本节原文
├─ 2 总体架构：治理层 + adapter
│   ├─ 2.1 三条架构规则                 ← <h3>，第二层节点
│   └─ 2.2 三种部署组合
├─ 3 十条硬规则
└─ …
```

## 2. 目标 / 非目标 / 反目标

**目标**

1. 上传一个 `.html` 或 `.md` 文件，先看到树的预览，确认后建成一个 topic。 **[owner]**（预览一步 **[agent]**）
2. 标题层级决定树：唯一的 `h1` 是 topic 标题，`h2` 是第一层，`h3` 第二层，以此类推。 **[owner]**
3. **每节原文就是该节点的讲解**（方案 A），来源标"导入"；节点上可以照常提问、开支线、记笔记、导出。 **[owner]**
4. 导入本身**不调用 LLM**，不花 token，结果是确定的：同一个文件、同样的选项，建出的树和内容相同。 **[agent]**

**非目标（这一版不做）**

- 按链接抓取：claude.ai artifact 要登录，Banyan 拿不到；owner 在浏览器里另存为 `.html` 再上传。
- 把原文提交进知识库（对话里的方案 C）：没选。
- 渲染 Mermaid：图按代码块原样保留，渲染另做（前端与 HTML 导出都要改）。
- 图片：不导入，留一行占位。
- 再次导入同一文件时去重或合并：每次导入都是一个新 topic。 **[agent]**
- PDF、Word、网页文件夹、一次多个文件。

**反目标（技术上能跑但算失败）**

- 导入的讲解在 UI 上看起来像模型写的（必须显示"导入自 <文件名>"）。
- 导入的 HTML 里的脚本、样式、外链在 Banyan 或导出的学习指南里生效。
- 双语文档导入后每段中英重复。
- 导入时悄悄花 token（自动生成讲解或笔记）。

## 3. 用户流程

1. 新建 topic 的入口旁边加"导入文档"，打开导入页（手机也能用）。选文件；可选所属 project。
2. **预览**：页面显示解析出的标题、导语（将作为 topic 的 goal）、树（每个节点的标题与正文字数）、警告
   （例如"3 张图片未导入""2 段 Mermaid 按代码保留""第 4 层以下并入上一层正文"）。
   如果文件是双语的（见 §5.3），显示语言选择：中文 / English，默认中文。
3. 可改 topic 标题；点"导入"。服务器建好 topic，跳到它的第一个节点。
4. 之后与普通 topic 一样：节点打开即见原文讲解，下面可以提问。没有正文的节点（例如只有子标题的 h2）
   在打开时按现有的 `manual` 讲解方式生成讲解（这会花 token，与普通 topic 相同）。

## 4. 方案与取舍

### 原文放在哪（owner 选 A，2026-12-05）

| | **A. 原文当讲解（选定）** | B. 只用标题，讲解重新生成 | C. A + 原文按节提议进 KB |
|---|---|---|---|
| 做法 | 每节原文写成节点 main 分支上的 assistant 消息，`source=imported` | 标题建树，原文作为参考材料喂给 `node.explain` | A 之外，每节入队 `kb_propose` |
| 好 | 零 token；内容就是原文；提问时以原文为上下文 | 讲解风格与其他 topic 一致 | 别的 topic 提问也能检索到 |
| 坏 | 讲解风格随原文 | 花 token，内容被改写 | 每节都要走 KB 审核 |

### 在哪解析（owner 选 1，2026-12-05）

| | **1. 后端解析（选定）** | 2. 前端解析 | 3. LLM 解析 |
|---|---|---|---|
| 做法 | 后端解析文件、返回预览，确认后一个事务建树 | 浏览器 `DOMParser` + turndown 转成 JSON 树，交给通用建树接口 | 模型读文档、输出树 |
| 好 | Server / Client 两版都能用；以后可加 CLI；清洗与建树在一处，pytest 测透 | 后端不加依赖，预览不用请求 | — |
| 坏 | 后端加 HTML 解析依赖 | 外部 HTML 不可信，后端仍要再清洗一遍，解析代码两份；CLI 用不了 | 花 token；同一文件每次结构可能不同。已排除 |

## 5. 解析规则（`banyan/importing/`，纯函数，不碰数据库）

输入是文件字节和文件名；输出是一个 `ParsedDocument {title, goal, language, languages_found, sections[], warnings[]}`，
`sections` 是树：`{title, body_md, children[]}`。

### 5.1 格式

按扩展名判断（`.html` / `.htm` / `.md` / `.markdown`），其他拒绝（422）。文件上限 `BANYAN_IMPORT_MAX_BYTES`，
默认 5 MB **[agent]**（那份手册约 783 行、远小于此）。编码 UTF-8；HTML 按 `<meta charset>`，解不开就 422。

### 5.2 标题 → 树

- HTML 的 `h1`–`h6`，Markdown 的 ATX `#`（与 Setext 标题）。代码块里的 `#` 不算标题。
- **topic 标题**：文档里恰好一个 `h1` 时用它，树从 `h2` 开始；否则（零个或多个 `h1`）用 HTML 的 `<title>`，
  再没有就用文件名去掉扩展名，树从文档里最浅的标题层级开始。
- 层级跳跃（`h2` 下直接 `h4`）按下一层处理。
- 超过 `BANYAN_OUTLINE_MAX_LEVELS`（3 或 4）的更深标题不建节点，原样作为加粗标题行并入上一层节点的正文，并给一条警告。
- 标题文本去掉原文的节号前缀：HTML 里的 `<span class="n">`；以及文本开头形如 `1`、`2.1`、`2.1.3` 后跟空白的编号
  （Banyan 自己编号，留着会变成 `2.1 2.1 三条架构规则`）。 **[agent]**
- **导语**：第一个成为节点的标题之前的正文，转成纯文本后存入 topic 的 `goal`（截到 goal 的长度上限）。
  文档的页头装饰（例如手册里 `header .hb` 的项目 / 日期表格）同样在第一个标题之前，会进 goal；为了不把它塞进去，
  goal 只取导语里的**段落**（`<p>`），不取表格与列表。 **[agent]**
- 每个节点的正文 = 它的标题到下一个同级或更浅标题之间、**不属于子节点**的内容。父节点只有子标题、没有自己的正文时，
  正文为空，不写讲解（§3 第 4 步）。
- 没有任何可用标题 → 422 "文档里没有标题，无法建树"。节点数超过 `BANYAN_IMPORT_MAX_NODES`（默认 200）→ 422。 **[agent]**

### 5.3 双语

判定为双语：HTML 里同时存在 class **token** 恰为 `zh` 与恰为 `en` 的元素（owner 的 artifact 的写法：`<p class="lede zh">`、`<span class="en">`；按 token 而不是子串，`content`、`hidden` 不算）。这时预览给出语言选择，
导入时删掉另一种语言的元素；标题里的双语 `span` 同样处理。topic 的 `language` 设为所选语言。
不是双语时不做处理，`language` 按正文中 CJK 字符占比判断：超过 30% 为 `zh`，否则 `en`。 **[agent]**
Markdown 不做双语判定。

### 5.4 HTML → Markdown 与清洗

- 先删掉：`script`、`style`、`link`、`meta`、`noscript`、`template`、`iframe`、`object`、`embed`、`form`、`button`、
  `input`、`select`、`svg`、`canvas`，以及 `nav`（手册的目录栏）与 `[aria-hidden=true]`、`[hidden]`。
- 转换：段落、强调、行内代码、链接（只保留 `http(s):` 与 `mailto:`，其余去掉链接只留文字）、有序 / 无序列表、
  引用、`pre` → 围栏代码块（保留语言 class）、`pre.mermaid` → ` ```mermaid ` 代码块、表格 → GFM 表格
  （单元格里的多段并成一行）、`<img>` → `[图片：<alt>]` 并计入警告、其余未知标签取文本。
- 公式：文本里的 `$…$`、`\(…\)` 原样保留，由现有的数学渲染处理。
- 结果不含任何原始 HTML：现有前端渲染与导出都把 Markdown 里的 HTML 当文字（导出另有 nh3 白名单），所以这里是第一道清洗，不是唯一一道。
- 库：builder 选一个 HTML 解析库（BeautifulSoup + `markdownify`，或 `selectolax` 自写转换），需在 Client 版的
  打包环境（macOS / Windows / Linux zip）里能装；版本锁定。

### 5.5 Markdown

用已有的 `markdown-it-py` 取 token 定位标题，正文按原文切片（不重新渲染），保留原有写法。正文里的原始 HTML 块原样保留为文字
（渲染时本来就不执行）。front matter（开头 `---` 块）丢弃，其中的 `title` 若有则作为 topic 标题的第一候选。

## 6. 建树（`services/doc_import.py`）

一个事务内：

1. 把 `create_topic` 拆出只 `flush` 不提交的 `add_topic`（`create_topic` = `add_topic` + `commit`，行为不变），导入调用 `add_topic` 建 topic（`title`、`goal`、`language`、`project_id`；`level` 取默认值），
   因而两版都入队 `collection_ensure`（Client 版的处理器建本地知识文件夹）。
2. 按先序建节点：`origin=outline`、`status=not_started`、`depth` 与 `position` 按树。 **[agent]**（不新增 `NodeOrigin`，省一次枚举迁移）
3. 正文非空的节点：建 `kind=main` 分支，写一条 assistant 消息：`status=done`、`content_md=正文`、`source=imported`、
   `provenance=import:<html|md>:<文件名>`、`path=[{"step": "import", "status": "ok", "detail": {"file": <文件名>, "format": <html|md>, "sha256": <文件哈希>, "language": <所选语言>}}]`（`messages.path` 是 `PathEntry` 列表）、
   `citations=[]`、不写 `usage_log`（没有 LLM 调用）。现有的 `explanation()` 查询（main 分支上第一条当前 assistant 消息）因此直接把它当讲解。
4. `outline_status=confirmed`，`explain_mode=manual`。
5. **不入队** `kb_propose`、`episode_submit`、`notes_update`、`node_explain`。

为什么不在导入时生成笔记：笔记由 `notes.update` 生成，每个节点一次 LLM 调用，手册约 30 个节点，违背目标 4。笔记照现有规则在节点上关闭支线或
标"好"时生成，届时把导入的讲解一并并入（`node_notes.incorporated` 已经记讲解的 message id）。代价：没提问过的节点在 HTML 导出里是空的。 **[agent]**

**导入讲解的行为**（各处按 `source == imported` 判断）：

- **信任级别（owner 选 A，2026-12-05）**：导入原文是 owner 自己挑的材料，与模型写的讲解同等对待：提问时原样进入上下文（不加 §6.2 的 nonce 包装）。
  `notes.update` 本来就把讲解包成 `<source-…>`，那里的 `kind` 由 `kb` 改为新的 `imported`（`pipeline/sources.py` 的 `SourceKind` 加一个值），不再把导入内容标成 KB。
  以后若要导入别人的网页，再改为不可信数据（方案 B）。
- 提问时作为节点讲解进入上下文，与现在一样截到 `EXPLANATION_CONTEXT_CHARS`（3000 字符）。长节的后半部分不会进上下文；这一版接受，记为已知限制。
- 不显示反馈按钮（good / wrong / incomplete）：反馈要带 steward 的 `retrieval_id`，导入消息没有；"重答"会让模型改写原文，违背方案 A。 **[agent]**
- 不能"重新生成讲解"。要换掉可以删节点或手动编辑大纲，这与现有行为一致。
- 来源徽章：`导入 · <文件名>`。

## 7. 对现有设计的修改

| 位置 | 改动 |
|---|---|
| §4 `messages.source` | 加 `imported`；迁移 0013：`message_source` 在两种方言里都是 VARCHAR + CHECK（`enum_column`，`native_enum=False`），用 batch 删掉并重建 CHECK（同 0011；遵守 0012 事故后的外键规则）。降级时存在 `imported` 消息则失败，先删除再降（同 0011 的做法，不改写来源） **[agent]**；带数据的升 / 降测试 |
| `AGENTS.md` 规则 5 | `source` 增加 `imported`：provenance 为 `import:<format>:<文件名>`，无 token 用量与引用，UI 显示导入来源。与对话导入草稿（`2026-12-03-chat-import-design.md`）共用这个值，那份草稿审批时 provenance 形如 `import:<provider>:<model>`，两者前缀相同 |
| §5 | 新增 5.6 "导入文档"，即本文 §3、§6 |
| §9 | `POST /imports/document/preview`、`POST /imports/document`（见下） |
| §11 | 导入页；节点页对 `imported` 讲解隐藏反馈与重新生成；来源徽章 |
| §12 | 新增一节"导入文档"及验收清单（§9） |

## 8. API

两个接口都是 `multipart/form-data`，都重新上传文件（服务器不保存上传文件，也不保存预览状态）。 **[agent]**

- `POST /imports/document/preview`：字段 `file`、`language?`。返回
  `{title, goal, format, languages_found: ["zh","en"] | [], language, nodes: [{title, depth, chars, has_body, children}], warnings: [{kind, count, detail}]}`。
  不写库。
- `POST /imports/document`：字段 `file`、`language?`、`title?`（覆盖解析出的标题）、`project_id?`。返回与 `GET /topics/{id}` 相同的结构。
  不存在的 project → 422；与预览同样的解析错误 → 422。

两者都要求 API token（与其他接口相同）。前端用 `pnpm gen:api` 重新生成客户端。

## 9. 验收

- 解析单元测试（固定样本，断言具体的树、正文、警告）：唯一 `h1` / 无 `h1` / 多个 `h1`；层级跳跃；超过层数上限并入正文；
  节号前缀去除；双语只留一种（标题与正文）；`script` / `style` / `nav` / 事件属性被去掉；`javascript:` 链接只留文字；
  `pre.mermaid` 变代码块；表格变 GFM；图片变占位；代码块里的 `#` 不算标题；Markdown front matter；无标题 422；超大文件 422。
- 一份**从那份手册裁剪出的样本**作为测试夹具（几个 h2、一个带 h3 的 h2、一张表、一个 Mermaid、双语段落），断言建出的树。
- 服务测试（PostgreSQL 与 SQLite 两种方言）：一个事务建出 topic、节点、main 分支与 `imported` 消息；`outline_status=confirmed`、
  `explain_mode=manual`；**没有**入队 `kb_propose` / `notes_update` / `node_explain` / `episode_submit`；入队了 `collection_ensure`；
  `usage_log` 无新行。
- 在导入的节点上提问：`FakeLLM` 收到的上下文里有原文讲解。
- 对 `imported` 消息的反馈接口返回 422（后端也拦，不只前端隐藏）。
- 迁移 0013 带数据升级、降级、再升级（两种方言）。
- 前端：导入页（预览、语言选择、导入后跳转）组件测试；e2e（三个视口）上传样本 → 预览 → 导入 → 左侧树与第一个节点原文可见 → 提问。
- 手动：导入真实的《llm-steward 学习手册》，截图左侧树与一个节点页。

## 10. 留给 builder 的

- HTML 解析与转 Markdown 的库（§5.4 的条件下）。
- 导入页的具体布局（遵守 `frontend/CLAUDE.md`）。
- 警告的具体文案。
