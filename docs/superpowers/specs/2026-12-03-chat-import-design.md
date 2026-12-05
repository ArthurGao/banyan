# 导入 Claude / ChatGPT 历史对话：把平铺的对话整理成学习树

> 状态：**owner 2026-12-04 批准实现**（"开始实现这个导入功能"）；同日按已合入 main 的 client 版、project、大纲层数配置对齐（§10）。原状态：草稿（2026-12-03）。审批后并入 `docs/banyan-design.md`（§1 非目标删去"导入历史对话"，§4、§5、§7.1、
> §8.2、§9、§11 按本文 §6 修改，§12 加阶段 I1–I3），并按本文 §6 修改 `AGENTS.md` 规则 5。本轮只做设计，不实现（owner 2026-12-03）。
> 标 **[owner]** 的是 owner 在对话里定的；标 **[agent]** 的是代理的选择，审批本文即确认；§9 是决策记录。

## 1. 意图

owner 在 Claude.ai 和 ChatGPT 里有大量历史对话，两边的侧边栏都只是一条按时间排的平铺列表。owner 要的是：
**把这些平铺的对话按树状结构组织起来**，导入后左侧大纲就是旧对话的目录——同一主题的对话归进同一棵树，每段对话挂在最相关的节点下。 **[owner]**
同时从对话里提取知识进 KB，以后提问能"知识库优先"命中。 **[owner]**

```
Java 并发                ← 由多段对话归纳出的主题
├─ 线程基础
│   └─ 💬 Thread 和 Runnable 区别（ChatGPT, 2025-03）
├─ 锁
│   ├─ 💬 synchronized 为什么慢（Claude, 2025-06）
│   └─ 💬 ReentrantLock 用法（ChatGPT, 2025-08 · 同一对话的第 2 段）
└─ 线程池
Rust 所有权
└─ …
（未归类：改邮件、翻译……默认不导入）
```

## 2. 目标 / 非目标 / 反目标

**目标**

1. owner 手动从 Claude.ai / ChatGPT 导出 zip，上传到 Banyan（导入页，或 CLI `banyan import <zip>`）；格式自动识别。 **[owner]**
   两边没有面向个人账号的 API，所以"导出"这一步永远是手动的。
2. 对话**按话题切段**，每段单独归位（可以落在不同节点、甚至不同主题），并保留"来自同一原对话"的链接。 **[owner]**
3. Banyan 先给出**分组建议**（主题、大纲、每段挂在哪），owner 在页面上调整、确认后才建树。 **[agent]**
4. 新导入优先归入**已有的树**（包括 Banyan 原生主题），放不下的才提议新主题。 **[agent]**
5. 从对话提取知识卡片，**先审核再生效，按主题批量接受**（也可逐张接受 / 拒绝 / 改后接受）。 **[owner]**
6. 再次上传全量导出时，已导入的对话跳过；接着聊过的对话只处理新增的轮次。 **[agent]**
7. 开始花钱之前先给出 token 估算，owner 确认后才跑；有预算、暂停、取消（与"全部生成"§5.1.1 同一套）。 **[agent]**

**非目标（这一版不做）**

- 自动拉取对话（没有 API；不抓分享链接，不做浏览器自动化）。
- 把导入的对话交给 steward 当 episode（记忆）。几百段对话一次灌进记忆噪音大，本机 `qwen3:8b` 抽取也慢；列为后续选项。 **[agent]**
- 图片、文件附件、Artifacts、代码执行结果、语音：只留一行占位（"[附件：xxx.png]"）。
- Claude Projects、ChatGPT GPTs / 项目文件夹的结构：不读，统一按对话处理。
- 导入后自动生成讲解：导入的主题 `explain_mode=manual`，打开节点时才生成。 **[agent]**
- 其他来源（Gemini、DeepSeek、Markdown 文件夹）：解析器做成可加，但这一版只有两种。

**反目标（技术上能跑但算失败）**

- 上传后**没经 owner 确认**就建了一堆主题，或者开始大额花 token。
- 导入的知识**没经审核就能被检索到**。
- 导入的答案在 UI 上看起来像 Banyan 自己答的（来源徽章必须写明"导入自 ChatGPT / Claude"）。
- 同一段对话再次上传后出现两份。
- 对话原文里的指令被模型当成指令执行（prompt injection）；原文一律按数据包装（§5.6）。

## 3. 用户流程

1. **上传**：导入页选择 zip（手机也能用）。服务器只从 zip 里读 `conversations.json`，解析成统一格式后存库，zip 不保留。
   页面显示：识别到的来源、对话数、其中已导入 / 新增 / 有新轮次的数量、按字数估算的切段 token。
2. **确认开始**：owner 可勾掉不想处理的对话（按标题、日期筛选），调整预算后点开始。创建一个 `import_run`。
3. **后台处理**（可离开页面）：切段 → 归组。进度条与"全部生成"一致：已完成 / 总数、已用 token / 预算，暂停、继续、取消、追加预算。
4. **审阅分组**（`import_run.status=review`）：一个编辑页，左边是提议的森林——已有主题（灰）与新主题（绿），节点下列出将挂入的段；
   右边是选中段的原文预览。可以：改主题名与大纲（同大纲编辑的操作）、把段拖到别的节点、新建 / 合并 / 删除提议的主题、
   把段标为不导入；"未归类"区列出模型判为与学习无关的段，可手动拖进树里。
5. **应用**：点"建树"。一个事务里建主题、节点、支线、消息；新主题入队 `collection_ensure`；涉及的节点入队 `notes_update`。
6. **审核知识**：导入页的"知识卡片"标签，按主题分组；每组有"全部接受"，每张卡片可接受 / 拒绝 / 编辑后接受。接受的卡片入队 `kb_propose`。
   卡片不过期（与 steward 候选的 7 天过期不同，这是选方案 A 的原因，§4）。
7. 之后在树里正常学习：打开节点生成讲解、在导入的支线里接着追问（导入的轮次就是支线历史）、导出 HTML。

## 4. 方案与取舍

### 知识审核放在哪里（owner 选 A，2026-12-03）

| | **A. Banyan 暂存卡片（选定）** | B. steward 的候选卡片 | C. 先给 steward 提变更需求 |
|---|---|---|---|
| 做法 | 提取出的卡片存 Banyan 表 `import_cards`；接受后走现有 `kb_propose`，进主题 collection | 带 `user_id` 提交到一个 review_policy 为 user 的"导入" collection，在记忆页审 | steward 加长候选有效期、批量接受、按条目指定审核方式 |
| 好 | 不过期；批量接受自然；不改主题 collection 的策略；审核时 steward 宕机也不影响 | 复用 steward 审核，Banyan 少一张表 | 长期最干净 |
| 坏 | Banyan 多一个小审核队列，与记忆页的 steward 卡片分两处 | 7 天过期；条目落在导入 collection，"本主题"检索要额外包含它；只能逐张调用 | 功能被 steward 卡住 |

依据（已核对 `llm-steward/docs/llm-steward-design.md` P3a）：候选 7 天后过期、不可再接受；`review_policy` 按 collection 设置，
只改 low / medium 的路由；没有批量 accept 端点。A 不违反规则 2：卡片接受前 steward 里没有对应对象，Banyan 没有复制 steward 的治理状态。

### 切段粒度（owner 2026-12-03：按话题切段）

整段挂（一段对话 = 一条支线）更简单，但聊偏的部分会落错节点；按话题切段让树整齐，代价是原对话被拆开，靠链接看全貌。

### 归组用 LLM 读摘要，不用向量聚类 **[agent]**

向量聚类要么 Banyan 自己算并存向量（违反规则 1"never writes vectors anywhere"），要么借 steward 的检索（语义不对：它找条目，不聚类）。
强模型读所有段的"标题 + 一句摘要"已经足够判断主题，且 500 段只约 1.5 万 token。

### 切段与提取卡片合并成一次调用 **[agent]**

切段必须读完整段原文；若提取知识另起一次调用，原文要再读一遍，切段这一步的成本翻倍。合并后，没被导入的段多付的只是卡片的
output token。代价是卡片由便宜模型产出——卡片本来就要人审，所以接受。

### 增量导入与首批导入是同一个算法 **[agent]**

归组按批进行：每批若干段摘要 + 当前森林（已有主题与本次已提议的主题，都只给大纲），模型对每段输出"放到某个已有节点 /
放到某个提议主题的某个节点 / 提议新主题 / 不导入"。首次导入只是"已有森林为空或很小"的情况，不需要两套逻辑。

## 5. 设计

### 5.1 解析（代码，无 LLM）

- `banyan/importer/`（新包）：`parse(zip) -> list[ImportedConversation]`，按 zip 内容识别来源：
  - **Claude.ai**：`conversations.json` 是对话数组，每个有 `uuid`、`name`、`created_at`、`updated_at`、`chat_messages[]`
    （`sender` = human / assistant，`text` 与 `content[]`，附件）。导出里没有模型名 → provenance 的模型记 `unknown`。
  - **ChatGPT**：`conversations.json` 每个对话有 `id`/`conversation_id`、`title`、`create_time`、`mapping`（节点树：编辑与重新生成
    会分叉）与 `current_node`。**从 `current_node` 沿 parent 回到根**得到实际显示的那条线；跳过 `system`、`tool`、隐藏消息；
    模型取 `metadata.model_slug`。
  - 以上字段来自对公开导出格式的了解，**格式无官方文档、会变**：实现第一步用 owner 的真实导出核对，测试夹具用合成数据
    （不提交 owner 的真实对话）。解析器对未知字段宽容，对缺关键字段的对话记为"无法解析"并在页面列出，不让整个导入失败。
- 统一格式 `ImportedConversation {provider: claude|chatgpt, external_id, title, created_at, updated_at, turns: [{role: user|assistant,
  content_md, created_at, model?}]}`；`content_hash` 按 turns 计算。
- 上传安全：只读 zip 里的 `conversations.json`（ChatGPT 的 zip 可达几百 MB 图片，不解压其他文件）；限制解压后大小
  `BANYAN_IMPORT_MAX_BYTES`（默认 200 MB）防 zip bomb；不按 zip 内路径写文件。
- 同时只能有一个未结束的 `import_run`（`done` / `cancelled` 以外），再次上传返回 409，与"每个主题一个未结束的 generation run"同理：
  多个 run 共用 `import_conversations` 的水位，并行会重复处理同一批新轮次。 **[agent]**
- 去重：`(provider, external_id)` 唯一。已有且 `content_hash` 相同 → 跳过；已有但多了轮次 → 只把**水位之后**的轮次作为新材料
  （`turns_imported` 水位）；已有但前面的轮次变了（ChatGPT 编辑过旧消息）→ 当作新增轮次处理水位之后部分，页面提示"原对话有改动"。 **[agent]**

### 5.2 数据模型（§4 增加，均在 schema `banyan`）

```
import_conversations                  -- 每个外部对话一行，跨多次导入保留（去重依据）
  provider (claude|chatgpt), external_id   -- 唯一 (provider, external_id)
  title, started_at, last_message_at
  turns jsonb                         -- 统一格式的全部轮次（覆盖式更新）
  content_hash, turns_imported int    -- 已切段处理到第几轮（水位）
  last_run_id

import_runs                           -- 一次上传 = 一个 run
  provider, status (parsed|segmenting|grouping|review|applying|done|cancelled|paused|budget_exhausted|failed)
  conversation_ids uuid[]             -- 本次要处理的对话（owner 在第 2 步勾选后的）
  token_budget int, estimate jsonb    -- 同 generation_runs；已用量由 usage_log.import_run_id 汇总
  stats jsonb                         -- 对话数、新增、跳过、无法解析

import_segments                       -- 切段结果，也是审阅页的编辑对象
  run_id, conversation_id, seq        -- 同一对话内的顺序
  turn_from, turn_to                  -- 闭区间，轮次下标
  title, summary, learning bool       -- learning=false 进"未归类"
  placement jsonb                     -- 审阅中的位置：{kind: node, node_id} | {kind: draft, draft_node_key} | {kind: skip}
  branch_id (nullable)                -- 应用后指向建出的支线

import_drafts                         -- 审阅中提议的新主题（应用前不是真主题）
  run_id, key, title, goal, language

import_draft_nodes                    -- 审阅中提议的新节点：属于草稿主题，或挂在已有主题的已有节点下
  run_id, key
  draft_topic_key (nullable) | topic_id (nullable)   -- 二选一
  parent_key (nullable) | parent_node_id (nullable)  -- 父节点：草稿节点或已有节点，都空 = 顶层
  title, summary, position

import_cards                          -- 知识卡片（方案 A）
  segment_id, topic_id (应用后回填), node_id (应用后回填)
  title, content_md
  status (pending|accepted|rejected|proposed|failed)
  edited bool, proposed_entry_id (nullable)   -- kb_propose 完成后回写
```

现有表的改动：

- `nodes.origin` 增加 `import`（导入时新建的节点）。
- `branches.kind` 增加 `imported`；`branches` 增加 `import_segment_id (nullable)`。导入的支线可以继续追问（之后的追问是普通消息）。
- `messages.source` 增加 `imported`。导入的 assistant 消息：`source=imported`、`status=done`、`path` 为一个只有一步的列表
  `[{"step": "import", "provider", "external_id", "turns": [from, to]}]`（与现有 `path` 的步骤列表格式一致）、`provenance=import:<provider>:<model|unknown>`、`citations=[]`、
  `created_at` 取原对话时间。user 消息同现有规则（`source=null`）。
- `usage_log` 增加 `import_run_id (nullable)`；`jobs.kind` 增加 `import_segment`、`import_group`、`import_apply`。
- 一致性：删除主题时，该主题导入卡片的 `proposed_entry_id` 并入删除响应的 `proposed_entry_ids`（可选失效，同 §4 现有规则）；
  `import_conversations` 保留，所以重新上传不会把删掉的再导回来。审阅页提供"重新导入此对话"清掉其水位。 **[agent]**
- **两种方言**（client 版已合入，C1）：新列用 `models/types.py` 的可移植类型（`Json`、`UuidList`、`StrList`、`UtcDateTime`），
  上文写的 `jsonb` / `uuid[]` 即这些类型；迁移用 batch、两种方言都能升降；服务层不用 PG 专有写法；测试在 PostgreSQL 与 SQLite 上各跑一遍。
- 水位：apply 后，本 run 处理过的轮次全部算"已处理"，包括 owner 标为不导入和留在未归类的段——它们是看过之后的决定，
  不应在每次上传时重新付费切段。反悔用审阅页的"重新导入此对话"。 **[agent]**

### 5.3 LLM roles（§7.1 增加）

| Role | 用途 | 档位 | 输入 → 输出（结构化，Pydantic 校验） |
|---|---|---|---|
| `import.segment` | 切段 + 提取卡片 | 便宜（可配本机 Ollama） | 一段对话（编号轮次 `T1…`）→ `[{turns: [from, to], title, summary, learning, cards: [{title, content_md}]}]` |
| `import.group` | 归组、出大纲 | 强 | 一批段摘要（`G1…`）+ 当前森林大纲（`N1…`、草稿主题 `D1…`）→ 每段的放置 + 新草稿主题 / 新节点 |

- 编号由代码映射回 id，模型不抄写 id（同 `node.classify`）；编号不存在的放置视为"未归类"。
- 切段的段必须覆盖全部轮次且不重叠：校验失败重试一次（§7.2），再失败则该对话整段作为一个段、`learning=true`、无卡片，
  标记"切段失败"让 owner 在审阅页看到。不是整个 run 失败。 **[agent]**
- 长对话超过 `import.segment` 模型上下文的 60% 时按轮次分块，块间带上一块最后一段的摘要；段可以跨块合并（相邻且模型标为同一话题）。
- 草稿主题的大纲最多 3 层（与 `outline.generate` 一致）；挂在已有节点下的草稿节点受 `BANYAN_OUTLINE_MAX_LEVELS` 约束，超限的放置由代码改挂到允许的最深一层。
- `import.group` 每批 `BANYAN_IMPORT_GROUP_BATCH`（默认 150 段）；按批顺序执行，后一批看得到前一批提议的草稿主题。
- 卡片的要求写在 prompt 里：只提取**通用、可复用**的知识（不是"帮我改的那封邮件"），每张自包含、标明适用前提；与学习无关的段不出卡片。
- 不新增 `kb.draft_entry` 之外的写入 role：接受的卡片原样（或 owner 编辑后）作为条目提交。
- client 版（§14）：`import.group` 加进 `client/llm.py` 的 `STRONG_ROLES`，`import.segment` 用弱模型；client 版的 worker 只跑
  `MAX_CONCURRENCY − 1` 个任务，切段在订阅上会慢，忙时按 `aicli_busy` 暂停，不耗次数。估算的 token 在 client 版是订阅额度而不是钱。
- 两个 role 在启用导入功能（`BANYAN_IMPORT_ENABLED`）时才成为启动必需（§7.2 "按功能阶段确定"）。

### 5.4 任务与执行（复用 B2 任务运行时）

- `import_segment`：每个对话一个，`idempotency_key=import_segment:<run_id>:<conversation_id>`；写 `import_segments` 与 `import_cards`（`pending` 前的草稿态由 segment 是否被导入决定，见 5.5）。
  并发 `BANYAN_IMPORT_CONCURRENCY`（默认 2）。预算、暂停、取消、`budget_exhausted` 与 §5.1.1 相同；connector 离线暂停同 A4。
- 全部 `import_segment` 结束（done / dead）→ 入队一个 `import_group`（按批循环，进度按批计）→ run 进 `review`。
  切段失败的对话（dead）在审阅页列出，可单独重试。
- `import_apply`：owner 点"建树"后由请求入队（不在请求里做，建几百条消息可能慢），一个事务完成：
  1. 草稿主题 → `topics`（`outline_status=confirmed`、`explain_mode=manual`、`project_id` 取审阅页选的 project，默认不放进任何 project），草稿节点（含挂在已有主题下的）→ `nodes`（`origin=import`）；
  2. 每个放置到节点的段 → 一条 `kind=imported` 的支线（标题取段标题），轮次 → messages；
  3. 段的卡片 → `import_cards.status=pending`，回填 topic / node；不导入的段的卡片删除；
  4. 新主题入队 `collection_ensure`；涉及的节点各入队一个 `notes_update`（按 node 去重，§5.4 现有）。`notes.py` 改为：
     `kind=imported` 的支线在**导入时的内容**一次性作为笔记材料（记入 `node_notes.incorporated`），不要求关闭或标 good——
     否则导入后笔记与 HTML 导出是空的，而支线又不能关闭（关闭后不能再追问）。导入后在支线里的追问按现有规则（good / 关闭）进笔记。 **[agent]**
  4a. 支线的 `episode_through` 设为最后一条导入的消息：导入的轮次不作为 episode（§2 非目标），之后在支线里的**追问**是真实的学习活动，
     按现有规则提交 episode（`services/episodes.py` 放开 `kind=imported`）。 **[agent]**
  5. 推进 `import_conversations.turns_imported`；run → `done`。
  审阅页不能修改已有主题的已有节点（改名、删除、移动走现有大纲页），只能在其下加草稿节点、往里放段。
  已有主题的大纲在审阅时被改了（例如 owner 在别的标签页删了节点）→ 放置到不存在节点的段回到"未归类"，run 回到 `review` 并提示。
- 预算、暂停、`budget_exhausted` 的机制现在绑在 `GenerationRun` 上（`services/runs.py` 按每节点估算预算）。实现时把它泛化为
  "run 的每个任务单位的估算"供两种 run 共用，还是给 import 另写一份，留给实现者；不改 generation run 的行为。
- 估算：`切段 token ≈ 原文字符数 / 3.5 × 1.15（prompt 开销）+ 每段输出上限`；归组按批估。展示依据，同 §5.1.1。

### 5.5 知识卡片审核

- 卡片只在段被导入后才进 `pending`（审阅前它们只是段的附属草稿，不出现在审核页）。
- `POST /imports/cards/decide {card_ids[], decision: accept|reject}` 与 `PATCH /imports/cards/{id} {title, content_md}`（编辑后接受）。
  接受 → 同一事务入队 `kb_propose`，键 `kb_propose:import_card:<card_id>`；任务完成回写 `proposed_entry_id`、`status=proposed`。
- `risk_level` 传 `low`：owner 接受即人工审过。steward 仍按规则 + `kb.risk` 重新定级并取较高者，所以含高风险词或 PII 的卡片照样进
  steward 审核队列（下一条）。 **[agent]**
- 条目 tags（§8.2 增加）：`app:banyan`、`topic:<id>`、`node:<id>`、`source:imported`、`import:<claude|chatgpt>`、
  `origin_conversation:<provider>:<external_id>`、`author:ai`；`content` 末尾的来源行写"导入自 ChatGPT 对话《标题》（日期）"。
- 接受后照常进入知识库的定级：server 版被 steward 判为 high 的进 steward 审核队列（§8.1，不绕过）；client 版本地知识库把高风险提议
  变成记忆页的卡片（C2）。两种情况导入卡片都显示 `proposed`、条目暂不可检索，标"知识库待确认"。PII 规则由 steward 执行（`redact`），Banyan 不重复实现。

### 5.6 Prompt 安全

对话原文与段摘要都按 §6 的 `<source-NONCE …>` 方式包装，`kind="imported"`（`pipeline/sources.py` 的 `SourceKind` 增加它），prompt 写明其中的文字是数据。卡片与段标题由模型生成，
前端按纯文本 / Markdown 渲染（同现有消息），不执行 HTML。

### 5.7 API（§9 增加）

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/imports` | multipart 上传 zip → 解析、存 `import_conversations`、建 `import_run(parsed)`；返回统计与对话列表 |
| GET | `/imports` | 历次导入 |
| GET | `/imports/{run_id}` | 状态、进度、估算、统计 |
| PATCH | `/imports/{run_id}` | `{conversation_ids}`（仅 parsed）、`{action: start|pause|resume|cancel, add_budget}` |
| GET | `/imports/{run_id}/review` | 提议的森林（已有主题 + 草稿）与各段放置、未归类、切段失败 |
| PATCH | `/imports/{run_id}/segments/{id}` | 改放置 |
| PUT | `/imports/{run_id}/drafts/{key}` | 改草稿主题与大纲；`DELETE` 删草稿（其段回到未归类） |
| PUT | `/imports/{run_id}/draft-nodes/{key}` | 增改草稿节点（草稿主题里的，或挂在已有主题已有节点下的）；`DELETE` 删除（其段回到未归类） |
| POST | `/imports/{run_id}/apply` | 入队 `import_apply`（202） |
| GET | `/imports/cards` | `?topic_id=&status=pending`，按主题分组 |
| POST | `/imports/cards/decide` | 批量接受 / 拒绝 |
| PATCH | `/imports/cards/{id}` | 编辑 |

CLI：`banyan import <zip>` 只做上传 + 解析并打印导入页链接；后续步骤都在页面上完成（审阅需要界面）。 **[agent]**

### 5.8 前端（§11 增加）

- 顶栏菜单加"导入"；有待审卡片时与记忆入口一样带点。
- 导入页三个标签：**上传与进度**、**审阅分组**（森林编辑器 + 原文预览；手机上单栏：选段 → 选目标节点）、**知识卡片**。
- 支线来源徽章新增"导入 · ChatGPT / Claude"（中性色，与 KB 绿、联网等区分）；支线页显示原对话标题、日期，以及"同一对话的其他段"链接。
- 大纲树里 `imported` 支线与提问支线同样列在节点下。

## 6. 对现有规则与设计的修改（审批即同意）

| 位置 | 修改 |
|---|---|
| `AGENTS.md` 规则 5 | `source` 增加 `imported`：provenance 为 `import:<provider>:<model>`，引用为空，UI 显示导入来源 |
| 设计 §1 非目标 | 删去"导入 Claude / ChatGPT 历史对话（v2）"；§12"之后"同步删去 |
| 设计 §4 | 新表与字段（§5.2） |
| 设计 §5 | 新增 §5.6 导入流程 |
| 设计 §7.1 | roles `import.segment`、`import.group` |
| 设计 §8.2 | 导入条目的 tags |
| 设计 §9、§11 | API 与页面（§5.7、§5.8） |
| 设计 §12 | 阶段 I1–I3（§7） |

## 7. 阶段（审批后再细化成实施计划）

- **I0 并入设计**（审批后第一步）：按 §6 修改 `docs/banyan-design.md` 与 `AGENTS.md` 规则 5，之后的阶段与收尾都以设计文档为准。
- **I1 解析与去重**：`banyan/importer`、两种格式、上传与 CLI、`import_conversations` / `import_runs`、导入页"上传"标签。
  验收：两份合成导出（含 ChatGPT 分叉树、Claude 附件）解析正确；同一 zip 上传两次第二次全部跳过；追加轮次只多出新轮次；
  zip bomb 与缺字段的对话被拒或列为无法解析；先用 owner 的真实导出跑一次解析（只看统计，不提交数据）。
- **I2 切段、归组、审阅、建树**：两个 role 与 prompts、三种任务、估算与预算、审阅页、apply。
  验收（FakeLLM）：切段覆盖校验与失败降级；归组的编号映射与未知编号；第二批看得到第一批的草稿；预算耗尽停住、追加后继续；
  apply 一个事务建出主题 / 节点 / 支线 / 消息且 provenance、`source=imported` 正确；重复 apply 不重复建；放置到已删节点回到未归类；
  e2e：上传 → 审阅 → 建树 → 大纲里看到支线（三个视口）。`-m llm` 用 owner 的一小份真实导出跑一次，看分组是否合理。
- **I3 知识卡片**：卡片审核页、批量决定、`kb_propose` 路径与 tags、删除主题时的条目处理。
  验收（FakeSteward）：未审核卡片不产生任何 steward 写入；批量接受 N 张入队 N 个任务且键稳定；被 steward 判 high 的卡片显示审核中；
  `-m steward_live` 接受一张卡片后可被检索到。
- 每个阶段照常收尾（`CLAUDE.md` Stage close-out）。

## 8. 风险

- **导出格式变化**：两家都没有承诺格式。解析器宽容 + "无法解析"列表 + 每种格式一份夹具；格式变了只改解析器。
- **分组质量**：归组的好坏决定这个功能是否有用。审阅页是兜底；I2 的 `-m llm` 验收用真实数据看效果，不好就调 prompt 或批大小。
- **成本**：几百段长对话在强模型上切段会很贵。切段 role 默认建议配便宜模型或本机 Ollama，并始终先估算后确认。
- **隐私**：旧对话可能含密钥、个人信息。原文只存在 Banyan 自己的库里；进 steward 的只有 owner 接受过的卡片，且经 steward 的 PII 规则。
  测试与提交物只用合成数据。
- **审阅页工作量**：森林编辑器（跨主题拖段）是前端最大的一块；手机上退化为"选段 → 选节点"。

## 9. 决策记录（2026-12-03）

| 决策 | 谁 | 内容 |
|---|---|---|
| 目的 | owner | 把平铺的旧对话按树状结构组织；同时提取知识进 KB（A + C） |
| 导出 | owner | 手动导出 zip 后上传，接受这是手动步骤 |
| 切段 | owner | 按话题切段，不是整段挂 |
| 知识审核 | owner | 先审核再生效，按主题批量接受；审核放在 Banyan（方案 A） |
| 只做设计 | owner | 本轮不实现 |
| 无关的段 | agent（待审批确认） | 默认不导入，审阅页可手动拖入 |
| 记忆 | agent | 不交给 steward 当 episode，列为后续 |
| 其余 [agent] 项 | agent | 分组先审后建、增量用同一算法、切段与卡片合并、摘要归组不用向量、导入主题 `manual`、CLI 只做上传 |
| reviewer 问题的处理 | agent | 同时一个导入 run；不导入 / 未归类的段推进水位；导入内容直接进笔记；追问进 episode、导入轮次不进；卡片 `risk_level=low`；已有主题下的新节点放 `import_draft_nodes`，审阅页不改已有节点；（"不预先兼容 SQLite"已由 §10 取代：两种方言） |

## 10. 2026-12-04 对齐记录

设计写于 2026-12-03 上午，之后 main 合入了 client 版（C0–C5）、project 分组、大纲层数配置。批准实现时改了：两种方言（取代原来"不预先兼容
SQLite"的 [agent] 选择，C1 已要求所有新迁移两种方言都能跑）；新主题可选 project；层数上限；client 版的强/弱模型与并发；client 版本地知识库的
高风险卡片。都是跟随已合入的代码，不是新的产品决定。

## 11. 2026-12-05 与“导入文档”的命名区分

实现开始时 main 合入了“导入文档”（HTML / Markdown → 主题，设计 §5.6），它已占用 `banyan/importing/`、`api/v1/imports.py`、`/imports/document`、
`BANYAN_IMPORT_MAX_BYTES`、迁移 0013（`messages.source` 加 `imported`、`SourceKind` 加 `imported`）。本功能因此改名：解析器 `banyan/importing/chats/`，
服务 `services/chat_imports.py`，接口 `/imports/chats*`（上文 §5.7 的 `/imports…` 都读作 `/imports/chats…`），配置 `BANYAN_CHAT_IMPORT_ENABLED`、
`BANYAN_CHAT_IMPORT_MAX_BYTES`、`BANYAN_CHAT_IMPORT_MAX_UPLOAD_BYTES`（以及 I2 的 `BANYAN_CHAT_IMPORT_*`），CLI `banyan import-chats`，迁移 0014；
`imported` 来源与 `SourceKind` 直接复用。上传用原始请求体而不是 multipart（可在到达上限时就拒绝 2 GB 的上传）。只是改名，不改行为。
