# Banyan 设计文档：KB 优先的个人 AI 学习系统

> 状态：设计稿 v0.3（2026-11-12）。代码由 Claude Code 按 §12 的阶段实现。
>
> v0.2 变更（设计 review，对照 steward `sdk/python/openapi.json` 与 `docs/llm-steward-design.md`）：§4 messages 增加
> `steward_retrieval_ids`、拆分引用与提议的条目 id，jobs 增加租约字段，exports 增加状态；§6 重写步骤与路径表，补
> `allow_web=false`、部分降级、讲解模式；§7.3 增加出站防护；§8 按 steward 真实 schema 改写（entry 没有 metadata /
> valid_to，用 tags；反馈按 `retrieval_id`；deprecate 需要 review scope；记忆默认自动写入）；§9 主题创建改为同步，定义
> SSE 中断语义与分层 health；§10 明确渲染栈与确定性定义；§12 B0 增加 steward contract spike，B1 搭 pipeline 骨架；
> §13 更新。
>
> v0.2 增补（同日）：§5.1 改为对话式入口，大纲确认后选择讲解生成方式（预读下一节 / 全部生成 / 只要大纲），全部生成走
> `generation_runs` + `node_explain` 任务，先估算再确认、有整次预算；§5.3 classify 可建议新节点；§2 记录不用 Temporal、
> 任务运行时不单独开 repo 的理由；§6.0 规定步骤形状以保留迁移 Temporal 的退路；§12 B2 承接这些功能。
>
> v0.3（2026-11-12，对照 steward `52a8d07`、lite-rag `20981c3`、lite-mem `7491e36`）：steward 默认记忆引擎由 mem0 换成
> lite-mem（mem0 仍可选），Banyan 接口不变，各处改为"steward 配置的记忆引擎"，§13 第 3 条关闭；§6.2 增加 prompt 注入防护
> （照搬 lite-rag 的 nonce 标签）；§8.1 增加 namespace 配置文件 `deploy/steward/banyan.yaml` 与模型生成条目自动生效的
> 例外说明（owner 选定，作者类型提为 steward 变更需求）；§8.3 `HttpStewardClient` 基于 steward Python SDK，契约测试
> 可用 SDK 的嵌入模式；§8.6 steward MCP 已可用；§12 B0 / B5 验收相应调整。

## 1. 概述

用 Claude 或 GPT 学习时，通常先列大纲，再一次学一两点，中途不断追问，形成很多支线。线性对话的问题是：支线把主线冲乱，长对话后期上下文变差，学过的内容聊完就沉底，最后还要手动整理笔记。

**Banyan**（榕树：主干之外不断长出气根，气根落地又成为新的支撑）把学习组织成一棵持久的知识树：

- 输入主题 → 生成**可编辑的大纲**（左侧）
- 每个节点先有一份**主讲解**，节点下面可以开多条**支线**提问、追问
- 每个问题**先查知识库**，由便宜的模型判断够不够，不够才交给强模型，必要时联网搜索
- 新答案经 llm-steward 治理后进入知识库，以后跨主题复用
- 每个节点维护一份**节点笔记**，最后导出为一份**自包含的 HTML 学习成果**，结构与大纲一致

### 目标

- 支线不打乱主线；每次调用只带相关上下文
- KB 优先，降低 token 消耗，并能量化节省了多少
- 支持 Claude、GPT、Gemini、DeepSeek、Kimi，按 role 配置模型
- 联网搜索在所有模型上行为一致
- 项目记忆：学习者的水平、偏好、薄弱点，长期生效且可审阅、删除（v1 为自动生效，见 §8.5 与 §13 第 8 条）
- 手机、iPad、电脑都能用（响应式网页，浏览器访问；PWA 暂不做，owner 2026-11-13 决定）
- 起步零成本：本机运行 + Tailscale，开发时可走订阅额度

### 非目标（v1 不做）

- 多用户、团队、计费
- 自己实现 RAG 或记忆引擎（由 llm-steward 及其引擎 lite-rag、lite-mem 负责）
- 离线使用
- Banyan 自己的 MCP server（共享记忆依赖 steward 的 MCP，见 §8.6）
- Claude Agent SDK 模式（v2 可选，见 §13）

### 核心术语

| 术语 | 含义 |
|---|---|
| Topic（主题） | 一次学习项目，例如“Kubernetes 网络” |
| Node（节点） | 大纲中的一点，树形，最多 3 层 |
| Explanation（讲解） | 节点的主讲解，节点的第一条 assistant 消息，位于 `main` 分支 |
| Branch（支线） | 节点下的一条问答线程；`main` 分支承载讲解，其余为提问支线 |
| Path（路径） | 一次提问在 ask pipeline 里走过的路线：`kb` / `llm` / `web` / `mixed` |
| Node notes（节点笔记） | 节点的结构化笔记，HTML 导出的唯一来源 |
| Instructions（主题指令） | 用户手写的主题级设置：目标、水平、偏好（“用 Java 类比”） |
| Memory（记忆） | 关于学习者的事实，由 steward 的记忆引擎抽取（默认 lite-mem），v1 自动生效、可删除（§8.5） |
| KB entry（知识条目） | steward 治理下的一条知识，内容存储在 lite-rag |

## 2. 关键决策

| 决策 | 选择 | 理由 |
|---|---|---|
| 知识与记忆 | 全部经 llm-steward | steward 已提供治理（候选 → 确认 → 生效、失效不删除）、联合检索、反馈、MCP；Banyan 不重复造 |
| KB 引擎 | lite-rag，作为 steward 的 `LiteRagProvider`，进程内模式 | 混合检索（BM25 + 向量 + RRF）、多 kb 联合检索；rerank 由 steward 自己做（§8.1）；单机少一个服务 |
| 记忆引擎 | steward 配置的记忆引擎，默认 lite-mem（2026-11-12 起；mem0 仍可选） | Banyan 不感知引擎：只经 steward 的 REST。lite-mem 自己抽取并消解冲突（新偏好取代旧偏好），向量用 bge-m3，与 lite-rag 一致 |
| 数据库 | PostgreSQL 18 + pgvector（与本机共享实例、CI 镜像一致），一个实例多个 schema | steward 及其引擎（lite-mem、lite-rag）共用；Banyan 用 `banyan` schema |
| 编排 | 确定性 pipeline + 单步 agent loop | 路由可预测、成本可控；只有作答一步需要工具循环 |
| 模型层 | Pydantic AI，包在 role 层后面 | 原生多 provider、结构化输出校验、工具调用；与 steward/lite-rag 的 role 约定一致 |
| 联网 | 自有 `web_search` / `web_fetch` 工具 | 各模型内置搜索不统一，DeepSeek 没有；自有工具保证一致 |
| 长流程 | 不用 Temporal | 每次请求秒级到分钟级；批量生成讲解（§5.1）是 N 个互相独立的短任务，不是长 agent：顺序由大纲决定，不等人，崩溃只损失一个节点。PG 任务表 + 租约 worker 覆盖进度、暂停、取消、重试、并发与整次 token 上限；整次上限在自有任务表里比在 Temporal 的逐 activity 重试里更容易卡住。引入条件见 §6.0 |
| 任务运行时 | 仓库内独立模块 `banyan/jobs/`，不单独开 repo | 通用部分很小（领取、租约、退避、死信），难点在业务；还没有第二个使用者，且其他项目技术栈不同（cairn 用 Temporal，CampaignOps 是 TypeScript）。import-linter 禁止它导入 Banyan 业务代码，将来第二个 Python 项目需要时可原样搬出 |
| 前端 | React + Vite SPA | 单用户 SPA，与 steward Admin 同栈；手机 / iPad 用浏览器访问（PWA 暂不做，owner 2026-11-13） |
| 部署 | 阶段一本机 + Tailscale；阶段二 Oracle Always Free | 零成本；本机可用订阅额度与 Ollama |

## 3. 总体架构

```mermaid
flowchart LR
  subgraph Clients
    P[手机 / iPad / 电脑 浏览器]
  end
  subgraph Banyan
    API[FastAPI /v1 + SSE]
    SVC[Services]
    PIPE[Ask pipeline]
    LLM[LLM role layer<br/>Pydantic AI]
    TOOLS[Tools: kb_search / web_search / web_fetch]
    W[Worker: jobs]
    EXP[HTML export]
  end
  subgraph Steward[llm-steward]
    GOV[治理 + 检索 + MCP]
    LR[(lite-rag 进程内)]
    M0[(lite-mem 进程内<br/>默认记忆引擎)]
  end
  PG[(PostgreSQL + pgvector<br/>schemas: banyan / steward / lite_mem / lite_rag)]
  OL[Ollama 本机<br/>bge-m3 / qwen3]
  EXT[模型 API / 订阅 gateway]
  SR[搜索 API]

  P --> API --> SVC --> PIPE --> LLM --> EXT
  PIPE --> TOOLS --> SR
  TOOLS --> GOV
  PIPE --> GOV
  SVC --> W --> GOV
  SVC --> EXP
  GOV --> LR --> PG
  GOV --> M0 --> PG
  M0 --> OL
  SVC --> PG
  LR --> OL
  GOV --> OL
```

### 职责边界

| 组件 | 负责 | 不负责 |
|---|---|---|
| Banyan | 学习树、讲解、支线问答、ask 编排、模型路由、联网、节点笔记、HTML 导出、用量统计、UI | 存储与治理知识、向量检索、记忆抽取 |
| llm-steward | KB 条目治理、记忆治理、联合检索、反馈与命中统计、MCP | 聊天、agent、学习业务 |
| lite-rag | 分块、embedding、BM25 + 向量混合检索 | 被 Banyan 直接调用（禁止） |
| lite-mem | 记忆抽取、冲突消解、记忆检索 | 被 Banyan 直接调用（禁止） |

## 4. 数据模型（schema `banyan`）

所有表有 `id`（UUIDv7）、`created_at`、`updated_at`。

```
projects                            -- 主题的分组（owner 2026-12-03）；只是 Banyan 的分组，不对应 steward 对象
  title

topics
  project_id (nullable)             -- 所属 project；删除 project 时置空，主题保留（迁移 0012）
  title, goal, level (beginner|intermediate|advanced), language (zh|en|mixed)
  instructions        text          -- 用户手写的主题指令
  steward_collection_id  text       -- 每个主题一个 steward collection
  status (active|archived)
  outline_status (draft|confirmed)  -- 用户确认大纲前不生成任何讲解（§5.1）
  explain_mode (all|prefetch|manual) -- 讲解生成方式（§5.1），可随时修改
  research_sources jsonb            -- 生成大纲时联网检索到的资料 [{url, title, fetched_at, summary}]，供所有节点讲解共享（B4）

nodes
  topic_id, parent_id (nullable), position (int), depth (0..3)   -- 上限由 BANYAN_OUTLINE_MAX_LEVELS（3 或 4，默认 3）定；数据库只拦 0..3
  title, summary
  status (not_started|learning|done)
  origin (outline|user|prerequisite|question)   -- 大纲生成 / 手动添加 / 插入的前置知识 / 由提问建议新增（§5.3）

branches
  node_id, kind (main|question), title
  closed_at, episode_through (nullable)   -- 最后一条已作为 episode 交给 steward 的消息（B5 水位，§8.5；替代未用的 episode_job_id）
  summary_md, summary_through (nullable)  -- 早期轮次的压缩摘要，覆盖到 summary_through 为止（B6，§5.3）
  -- 唯一约束：每个节点至多一个 kind=main 的分支

generation_runs                      -- 一次"全部生成"（§5.1）
  topic_id, status (running|paused|budget_exhausted|cancelled|done)
  node_ids uuid[]                    -- 本次要生成的节点，按大纲深度优先顺序
  token_budget int                   -- 已用 token 不存列，每次由 usage_log.generation_run_id 汇总（B2）
  estimate jsonb                     -- 开始前给用户看的估算 {nodes, tokens_per_node, total, basis}

messages
  branch_id, role (user|assistant)
  status (streaming|done|aborted|failed)   -- user 消息恒为 done；见 §9 提交点与中断语义
  content_md
  source (kb|llm|web|mixed|imported|null)  -- user 消息为 null；imported = 导入文档的原文讲解（§5.6，迁移 0013），或导入的历史对话里的回答（§15，I2）
  path jsonb          -- 走过的 pipeline 步骤与判定结果（§6.4）
  provenance text     -- role:provider:model，多个用逗号分隔
  citations jsonb     -- [{kind: kb, entry_id, item_id, retrieval_id}, {kind: web, url, title, fetched_at}]
  steward_retrieval_ids text[]   -- 本次 ask 的每次 steward 检索返回的 retrieval_id（§6.2 按范围可能多次）；反馈必须带它
  cited_entry_ids text[]         -- 答案引用的 KB 条目（检索结果中 kind=entry 的 id；memory 不算引用）
  proposed_entry_ids text[]      -- 由本答案的 kb_propose 任务创建的条目 id，任务完成后由 worker 回写（写入前为空）
  feedback (none|good|wrong|incomplete), feedback_note
  superseded_by (nullable)   -- 反馈后重答，旧消息指向新消息
  valid_to (nullable)        -- web / mixed 答案的知识有效期：所引网页最早的 fetched_at + BANYAN_WEB_VALID_DAYS（B4，§8.2）

node_notes
  node_id (unique), content jsonb, version int
  incorporated jsonb                -- 已并入的讲解 message id 与已关闭支线 id（B2）：合并后的任务仍能把新材料各取一次
  -- content: {summary, key_points[], examples[], pitfalls[], branch_highlights[{branch_id, question, answer_md, message_id}]}

usage_log
  topic_id, message_id (nullable), generation_run_id (nullable), role, provider, model
  attempt int                 -- 同一 role 调用的第几次尝试（结构化输出校验失败重试 = 新的一行）
  input_tokens, output_tokens -- provider 未返回时为 null
  path_kind, ok bool, error_kind (nullable: timeout|provider|validation|budget|aborted), latency_ms

jobs
  kind (node_explain|collection_ensure|kb_propose|kb_feedback|kb_deprecate|notes_update|episode_submit|export_render)
  payload jsonb, idempotency_key (unique), status (pending|running|done|failed|dead)
  attempts, run_after, last_error
  locked_at, locked_by (nullable)   -- 租约：worker 领取时写入；超过 BANYAN_JOB_LEASE 未完成则视为可重领
  dedupe_key (nullable)             -- 同 key 的 pending 任务只保留一个（notes_update 按 node_id）

exports
  topic_id, notes_versions jsonb, status (pending|done|failed), error, html (text, nullable), created_at

import_conversations                  -- 导入的历史对话，每个外部对话一行，跨多次导入保留（§15；I1，迁移 0014）
  provider (claude|chatgpt), external_id   -- 唯一 (provider, external_id)
  title, started_at, last_message_at, turns jsonb（统一格式的全部轮次，覆盖式更新）
  content_hash, prefix_hash (nullable), turns_imported int  -- 水位：已处理到第几轮；prefix_hash = 水位前轮次的哈希
  last_run_id (nullable)

import_runs                           -- 一次上传 = 一个 run（§15；I1）
  provider, status (parsed|segmenting|grouping|review|applying|done|cancelled|paused|budget_exhausted|failed)
  active (true|null)                  -- 未结束时为 true，唯一索引保证同时只有一个未结束的 run；
                                      -- 由 status 推出（模型 @validates），CHECK 约束保证两者一致
  conversation_ids uuid[]             -- 选中要处理的
  items jsonb                         -- 上传时每段对话的分类：[{id, state, pending_turns, pending_chars}]，读时不再加载 turns
  token_budget int, estimate jsonb, stats jsonb

-- I2（迁移 0015，两种方言）：
import_segments                       -- 一段对话在一次 run 里切出的一个话题段
  run_id, conversation_id, seq（唯一 run+conversation+seq）, turn_from, turn_to（0 起、含两端）
  title, summary, learning bool, segment_failed bool（模型两次都切不对，整段对话成一段）
  placement jsonb|null                -- null 待归组；{kind: node, node_id} | {kind: draft, key} | {kind: skip} | {kind: unsorted}
                                      -- 存 SQL NULL 而不是 JSON null（NullableJson），归组按 IS NULL 取
  branch_id (nullable)                -- apply 后建出的支线
import_drafts                         -- 提议的新主题：run_id, key（唯一 run+key）, title, goal, language
import_draft_nodes                    -- 提议的新节点：run_id, key, draft_topic_key | topic_id（二选一，CHECK），
                                      -- parent_key | parent_node_id（至多一个，CHECK）, title, summary, position；
                                      -- topic_id / parent_node_id 级联删除：已有主题或节点删掉后它随之消失
import_cards                          -- 段里提取的知识卡片：segment_id（级联）, topic_id / node_id（apply 后填）,
                                      -- title, content_md, status (draft|pending|accepted|rejected|proposed|failed), edited, proposed_entry_id
nodes.origin 加 `import`；branches.kind 加 `imported` + import_segment_id；usage_log.import_run_id（部分索引）；
jobs.kind 加 import_segment | import_group | import_apply
-- I3 再加：卡片审核与 kb_propose（docs/superpowers/specs/2026-12-03-chat-import-design.md §5.2）
```

一致性规则：

- 一条 assistant 消息、它的 `usage_log` 行和后续 `jobs` 在同一事务写入。消息在 LLM 调用**完成后**提交（§9 SSE 语义）。
- 每次 LLM provider 尝试一行 `usage_log`，包括失败和校验重试；`ok=false` 时 token 可为 null。
- 删除节点时级联删除其支线与消息。已提议到 steward 的条目**不自动失效**（§13 第 4 条，保守选项）：删除响应返回受影响的
  `proposed_entry_ids`，UI 提示用户可选择"同时失效这些知识"，用户确认后入队 `kb_deprecate`。
- 删除主题（owner 2026-11-13）同理：级联删除节点、支线、消息、笔记、全部生成的 run 与导出；`usage_log` 保留（`topic_id`
  置空，用量总数不变）；条目默认保留，勾选后在同一事务入队一个 `kb_deprecate`。steward 里的集合、记忆与 episode 不动。
  指向已删除行的待办任务由 worker 静默结束。
- `node_notes.version` 每次更新 +1，更新用乐观锁（`WHERE version = :expected`）；同一节点的 `notes_update` 任务按
  `dedupe_key` 合并，worker 一次只处理一个节点的笔记。导出记录所用版本，便于判断是否需要重新导出。
- worker 领取任务用 `SELECT … FOR UPDATE SKIP LOCKED`，并写 `locked_at/locked_by`；进程崩溃后租约过期的 `running`
  任务由其他 worker 重领。重试指数退避，`attempts ≥ BANYAN_JOB_MAX_ATTEMPTS` 进 `dead`。**所有重试必须在首次尝试后
  24 小时内结束**（steward 的 `Idempotency-Key` 只保留 24 小时，§8.4），所以退避上限与最大次数的乘积受此约束。
- `idempotency_key` 由业务来源派生（如 `kb_propose:<message_id>`），不是随机值，重试复用同一个。
- **任务运行时的细则（B2 实现，`banyan/jobs/`）**：每次领取生成一个 token 写进 `locked_by`，心跳、完成、失败都要匹配它，
  丢了租约的处理器被取消、结果作废；有并发上限的种类在一个锁下"计数 + 领取"（PostgreSQL 用事务级 advisory lock；SQLite 即 client 版
  只有一个进程，用进程内的锁）；同一 `dedupe_key` 同时只跑一个任务。时间一律取**应用时钟**（`banyan/storage/clock.py`，UTC；
  C1 起取代数据库时钟，因为 SQLite 没有时区）：前提是 API 与 worker 在同一台主机上，或主机时钟已同步——两种形态都满足。
  暂停或超预算的 run 把等待中的任务挂起（`run_after = PARKED`，固定的 9999-12-31 UTC；C1 前是 PostgreSQL 的 `'infinity'`，
  迁移 0010 换掉），恢复时立即到期；run 的状态在它的任务结束
  （done / dead）时结算，读进度不写库。一个 run 启动时若某节点已有 prefetch 任务在等，那个任务改归这个 run。
- **流式回答保活**：回答进行中每 `BANYAN_STREAM_STALE_S / 3` 刷新一次占位消息的 `updated_at`；清扫器只把超过 `BANYAN_STREAM_STALE_S`
  没刷新的 `streaming` 占位改成 `failed`（进程死掉留下的），不会误伤正在进行的长回答。
- **steward 的 4xx 是终态**：steward 把 4xx 答复存在该幂等键下并在 24 小时内原样重放（只有 5xx 释放键，B0 spike 实测）。所以
  `StewardRejected`（4xx）让任务直接进 `dead`，不重试；修好原因（如 key 缺 scope）后由人重新入队，新任务带新的键
  （原键加 `:<n>` 后缀）。`StewardUnavailable`（网络、超时、5xx）照常退避重试。

## 5. 学习流程

### 5.1 创建主题与大纲（对话式入口）

入口是一个对话框，但流程由代码驱动，不是自由对话的 agent（规则 3）：

1. **输入课题**：用户在对话框里输入要学什么，例如“我想学 Java”。
2. **固定的几个澄清问题**：目标、当前水平、语言。问题由前端按固定顺序以对话气泡呈现，有默认值、可跳过，不调用 LLM；答案写入 `topics.goal / level / language`。
3. **生成大纲**：`outline.generate`（强模型）返回结构化大纲：2–3 层（`BANYAN_OUTLINE_MAX_LEVELS=4` 时也只生成 3 层，第 4 层只能手动加或拖出来）、建议 6–15 个顶层节点，每个节点带一句 summary。配置了搜索 provider 时（B4 起）先联网**一次**（查询 `<标题> <目标> learning path`，6 条结果）检索课程大纲与权威资料，作为 `W#` 资料放进大纲 prompt，结果存入 `topics.research_sources`（重新生成时替换）；后面所有节点的讲解与提问都把这份资料放进初始上下文、`web_fetch` 白名单包含其 URL，不再逐节点重复检索同类内容。SSE `path` 多一步 `research`（`ok` / `unavailable`）。搜索失败不算大纲失败：照常生成，`research: unavailable`，`done.warnings=["research_unavailable"]`（与第 8 行同类的降级）。
4. **编辑并确认大纲**：增删、重命名、拖动（可跨层）、升级 / 降级、插入前置节点（`origin=prerequisite`）。确认后在编辑模式里同样可以。用户点“确认大纲”后 `outline_status=confirmed`。**确认之前不生成任何讲解**，避免为将被删改的节点花钱。
5. **选择讲解生成方式**（`topics.explain_mode`，之后可随时修改）：

| 方式 | 行为 | 适合 |
|---|---|---|
| `prefetch` 预读下一节（**默认**） | 用户打开第 N 个节点的讲解时，若大纲顺序中紧随其后的第 N+1 个节点还没有讲解，后台生成它；只看这一个节点，重复打开第 N 节不会继续往后预读（2026-11-13 实测：原先每次刷新都往后多生成一节）。后台生成的讲解不改节点状态，用户打开时才算“学习中”（§5.5） | 大多数情况：体验接近全部生成，成本跟着学习进度走 |
| `all` 全部生成 | 创建一个 `generation_run`，后台为全部节点生成讲解（§5.1.1） | 想先拿到一份完整资料 |
| `manual` 只要大纲 | 只在用户打开节点时生成讲解（§5.2） | 只想按需学习、最省 |

6. Banyan 入队 `collection_ensure`，由 worker 在 steward 创建该主题的 collection 并回写 `steward_collection_id`（失败重试，不阻塞学习；collection 就绪前 retrieve 视为 §6.4 第 8 行）。

三种方式产生的数据完全相同：讲解都是节点 `main` 分支上的第一条 assistant 消息，都走 ask pipeline（§6，`mode=explain`），都有 provenance、KB 回写与 `notes_update`。之后的追问、笔记、导出没有区别。每个节点是否联网仍由 `judge.freshness` 决定，不因“全部生成”而逐节点强制联网；KB 中已有的内容照常命中路径 1。

#### 5.1.1 全部生成

- **先估算再确认**：`estimate = 节点数 × 每节点 token`。每节点 token 取本机 `usage_log` 中 `node.explain` 最近 50 次的中位数；没有历史时用 `BANYAN_EXPLAIN_TOKENS_ESTIMATE`（默认 20,000）。前端展示节点数、估算总 token 与依据，用户确认后才开始，可调整 `token_budget`（默认 `BANYAN_BULK_MAX_TOKENS`）。
- **执行**：为每个节点入队一个 `node_explain` 任务（`idempotency_key=explain:<node_id>`，`dedupe_key` 相同），由 worker 执行与交互式讲解相同的 pipeline。同时运行的 `node_explain` 不超过 `BANYAN_BULK_CONCURRENCY`（默认 2），避免撞到 provider 限流或订阅额度。
- **预算**：worker 领取下一个节点前汇总 `usage_log` 中该 run 的 token；若 `tokens_used + 每节点估算 > token_budget`，run 转为 `budget_exhausted` 并停止领取，前端提示“已用 X，继续需要追加预算”。已在运行的节点跑完不中断，所以并发 > 1 时最多超出 `并发 - 1` 个节点的量。追加预算或 `resume` 后，该 run 等待中的任务立即到期（不等退避）。
- **暂停 / 取消**：`paused` 时 worker 不再领取该 run 的任务，`running` 恢复；`cancelled` 把未领取的任务标为 `dead`（`last_error=cancelled`）。
- **失败**：单个节点按任务重试规则重试，进 `dead` 后在进度里标红，可单独重试；其余节点不受影响。全部节点 `done` 或 `dead` 时 run 为 `done`。
- **与交互式讲解的互斥**：同一节点的讲解只能有一个 `streaming` 消息（§9）。用户打开一个正在后台生成的节点时，看到“生成中”并轮询；节点已有 `done` 的讲解时，`node_explain` 任务直接成功返回（no-op）。
- **预读**（`prefetch`）复用同一个 `node_explain` 任务，不建 run，不设整体预算，每次只预读一个节点。

### 5.2 节点讲解

打开节点时若 `main` 分支为空，触发讲解：同样走 ask pipeline（§6），`mode=explain`，问题为固定模板“讲解节点 X（在主题 Y 的大纲上下文中）”。`mode=explain` 对 pipeline 的影响只有两点：(1) 作答一步的 role 由 `answer.compose` 换成 `node.explain`（同一个 agent loop、同一组工具，不同 prompt 模板与模型配置）；(2) judge 用 `BANYAN_JUDGE_THRESHOLD_EXPLAIN`（默认 0.85，高于提问的 0.7），且 `judge.sufficiency` 的 prompt 要求检索内容覆盖该节点 summary 列出的要点。命中时仍由 `answer.from_kb` 组织讲解。

### 5.3 支线提问

- 节点下“新建支线”或直接在讲解下提问（自动建支线）。
- **快速提问**：不选节点直接问，`node.classify`（便宜模型）把问题归到最相关的节点，用户可事后移动支线（`PATCH /branches/{id} {node_id}`）。**分两步**（owner 2026-11-12 决定）：`POST /topics/{id}/classify` 返回 JSON；前端在 `confident=false` 时询问用户，然后 `POST /topics/{id}/quick-ask` 带 `node_id`（选定的节点）或 `new_node`（确认新增）建支线并流式作答。大纲以 `N1…` 编号交给模型（不让模型抄写 id），代码把编号映射回节点；编号不存在等于没有合适节点。
- **大纲随提问生长**：`node.classify` 的结构化输出为 `{node_id | null, confidence, suggested_node?: {title, summary, parent_id, position}}`。`node_id=null`（大纲中没有合适节点）或 `confidence < BANYAN_CLASSIFY_THRESHOLD` 时，前端提示“大纲里没有这部分，是否新增节点「X」（挂在「Y」下）？”。用户确认 → 插入 `origin=question` 的节点，问题成为该节点下的第一条支线；用户拒绝 → 归到用户选的节点。是否新增节点由用户决定，模型只给建议。
- 支线内可连续追问，上下文为：主题指令 + 节点 summary + 节点讲解摘要 + 本支线历史（超预算时由 `branch.compress` 压缩早期轮次）。B6 实现：历史 = 支线摘要（`branches.summary_md`）+ 摘要水位之后的轮次，最新的在预算内保留原文；有轮次被裁掉而摘要没覆盖时，回答的事务里入队 `branch_compress`（同一支线去重）。worker 用便宜模型把"旧摘要 + 早期轮次"压成新摘要，只保留能放进半个预算的最新整轮，比较并推进水位，记录用量。提问不等压缩：溢出后的下一问照旧裁剪。被重答取代的答案不进摘要。

### 5.4 节点笔记

每次讲解完成、或支线中一条答案被用户标 good / 关闭支线时，入队 `notes_update`。`notes.update` 角色读取当前笔记与新内容，输出新的结构化笔记（JSON，经 Pydantic 校验）。笔记是 HTML 导出的唯一来源。

### 5.6 导入文档（2026-12-05）

上传一个 `.html` / `.md` 文件，预览后建成一个主题：标题层级成树（唯一的 `h1` 是主题标题，`h2` 第一层，`h3` 第二层……），每节原文是该节点的讲解（main 分支上一条 `source=imported` 的 assistant 消息，不调 LLM、不花 token），主题直接 `outline_status=confirmed`、`explain_mode=manual`。导入不入队 `kb_propose` / `episode_submit` / `notes_update` / `node_explain`。导入的讲解不接受反馈、不能重新生成；提问时与模型写的讲解同等进入上下文（owner 2026-12-05 选信任级别 A），`notes.update` 包装它时 `kind=imported`。解析规则、清洗与双语处理见 `docs/superpowers/specs/2026-12-05-doc-import-design.md` §5–§6。

### 5.5 学习状态

完全由数据计算，不调用 LLM：节点状态（打开过讲解 → learning，用户标记完成 → done）、各节点提问次数、被标 wrong/incomplete 的次数（薄弱点信号）。这些信号写入记忆 episode 的上下文，供 steward 的记忆引擎抽取。B5 实现（`services/learning_state.py`）：当前节点的标题与状态、该节点被提问的次数、其答案被标 wrong / incomplete 的次数，主题进度（done / learning / not started 各几个）与最薄弱的 3 个节点；作为 episode 最后一条 `system` 消息，注明"由 Banyan 根据学习者的活动计算，不是学习者说的"。

## 6. Ask pipeline

所有“需要一个答案”的场景（讲解、批量或预读讲解、提问、快速提问）都走同一个 pipeline。外层是确定性代码，只有作答一步是 agent loop。请求内（SSE）与 worker 内（`node_explain`）调用的是同一个 pipeline 函数，区别只在输出：SSE 把事件推给客户端，worker 丢弃 token 事件、只保留结果。

### 6.0 步骤的形状（为将来迁移 Temporal 保留退路）

- 每一步是 `async def step(inp: StepInput, deps: Deps) -> StepOutput`：输入输出都是可序列化的 Pydantic 模型，不读写共享可变状态，所有 I/O（LLM、steward、搜索、DB）只经 `deps` 注入的接口。
- 编排函数只串联步骤并根据输出分支，自身不做 I/O。
- 这正是 Temporal activity / workflow 的形状，而 Pydantic AI 原生支持 Temporal 持久化执行。将来若需要，可以把步骤包成 activity、编排函数包成 workflow，不必重写。
- **引入 Temporal 的条件**（满足其一再考虑）：单个节点的生成变成多步链条（调研 → 起草 → 审校 → 修订），每步都贵，崩溃后从头重跑代价不可接受；或者出现跨天等待人或定时器的流程。届时整次运行的 token 上限仍在自己的 activity 里计数（KB `global/llm-app-architecture.md` §7.2）。

### 6.1 输入

```
AskRequest:
  topic_id, node_id, branch_id
  question
  mode: explain | ask
  force_llm: bool = false      -- 反馈“不对/不完整”后重答时为 true
  allow_web: bool = true       -- false 时 compose 不挂 web_search / web_fetch 工具
```

### 6.2 步骤

每一步在 `path` 中记录 `{step, status, detail}`；下面写明每种情况是否执行该步。

1. **scope**：组装检索范围与上下文骨架。范围依次为：当前节点（`collections=[本主题]`，`filters.tags=["node:<node_id>"]`）→ 本主题（`collections=[本主题]`，无 tag 过滤）→ 本 project（`collections=[同 project 的活跃主题]`，主题属于某个 project 时才有，2026-12-03）→ 全部主题（`collections=[全部活跃主题]`）。与上一个范围的 collection 集合相同的范围不再查（只有一个主题、project 里只有本主题、全部主题都在本 project 里）。每个范围是一次独立的 steward `retrieve` 调用（steward 不支持一次请求内的分层范围）。
2. **freshness**（`judge.freshness`，便宜模型）：问题是否依赖时效信息（版本、价格、近期动态、“最新”）？是则标记 `needs_web`。`force_llm=true` 时跳过（重答不改变问题的时效性，沿用原消息 `path` 中的判定）。
3. **retrieve**：**所有情况都执行**（包括 `needs_web` 与 `force_llm`，检索结果仍作为 compose 的初始上下文）。按范围由近到远依次调用 steward，`include_memory=true`，`format=context`，直到累计 `top_k` 条或达到 `BANYAN_CONTEXT_BUDGET`；记录每次的 `retrieval_id`。结果中 `kind=memory` 的条目只进上下文，不计入"检索到的知识"，也不作为引用。
   降级规则：steward 连接失败、超时、非 2xx，或响应 `degraded` 包含 `"kb"` → 本次 ask 视为 `retrieve: unavailable`，跳过 judge，直接进入 compose，上下文中只保留已拿到的 memory（若有）。`degraded` 只含 `"memory"` 不算降级。
4. **judge**（`judge.sufficiency`，便宜模型）：输入问题与检索结果，输出 `{sufficient: bool, coverage: 0..1, missing: [..]}`。命中条件：`sufficient` 且 `coverage ≥ 阈值`（提问 `BANYAN_JUDGE_THRESHOLD`，讲解 `BANYAN_JUDGE_THRESHOLD_EXPLAIN`，§5.2）。**跳过** judge 的情况：`force_llm`、`needs_web`、检索降级、检索到的知识条目为 0。
5. **answer**：
   - 命中 → `answer.from_kb`（便宜模型）：只用检索内容组织答案，必须引用条目；`source=kb`。检索到的条目在 prompt 里标成 `S1…Sn`
     （记忆标 `M1…`，只作上下文），答案用 `[S1]` 引用；代码把出现的标号映射回条目，写入 `citations`（entry_id、item_id、
     retrieval_id；steward 的 `document` 类结果只有 item_id，没有 entry_id）与 `cited_entry_ids`，并在答案完成后、writeback 之前逐条发 SSE `citation`。**一条有效引用都没有 → 当作失败答案（第 7 行），不改走 compose**（owner 2026-11-12 决定：没有出处的答案
     不进笔记、不进 KB）。未命中时 judge 给出的 `missing` 放进 compose / node.explain 的 prompt。B3 起 freshness 与 retrieve 并发，三个检索范围也并发、
     按近到远合并去重、截到 `top_k`，合并后的总量也不超过 `BANYAN_CONTEXT_BUDGET`（每个范围向 steward 各要一份完整预算）。
   - 未命中或跳过 judge → `answer.compose`（`mode=explain` 时为 `node.explain`；强模型，agent loop）：工具 `kb_search`，以及 `allow_web=true` 时的 `web_search`、`web_fetch`；检索结果与 `missing` 作为初始上下文；`max_steps`、`max_tokens` 受预算限制。资料编号：知识库条目 `S1…`（检索到的、`kb_search` 找到的），记忆 `M1…`（只作上下文），网页 `W1…`（主题的 research、`web_search` 结果、`web_fetch` 读过的页）；答案用 `[S#]` / `[W#]` 引用。`source` **由代码按引用决定**（B4 起；原设计是 compose 自报再校验，效果相同、少一条规则）：引用了 `[W#]` 且没有 `[S#]` → `web`；两者都有 → `mixed`；没有 `[W#]` → `llm`。web citation 为 `{kind: web, url, title, fetched_at}`，`fetched_at` 取实际读页时间（只看过搜索摘要时为搜索时间）。工具做不成事（搜索失败、URL 被拒、抓取失败）时把原因作为工具结果交给模型，记入 `path.answer.detail.tools`（每次调用：名称、query 或 url、状态，失败时附原因），不算 role 失败；格式错误的 URL 也是被拒，不是失败；超过 `BANYAN_ANSWER_MAX_STEPS` 次模型请求或 `BANYAN_ANSWER_LOOP_TOKENS` 总 token 是 `budget` 失败（第 7 行）。整个循环的超时是 `BANYAN_ANSWER_TIMEOUT_S`（默认 180 s，含搜索与抓取）。
   - `needs_web` 且 `allow_web=false`：仍走 compose（无 web 工具），`path.freshness.detail = "needs_web_but_web_disabled"`，SSE `done` 带 `warnings: ["stale_risk"]`，前端在消息上显示"未联网，可能过时"。不拒答。
6. **writeback**（同一事务入队）：
   - 来源为 `llm` / `web` / `mixed` 的答案 → `kb_propose`：由 `kb.draft_entry` 把“问题 + 答案”整理为知识条目（§8.2 的 tags 编码），web 来源额外带 `url`、`fetched_at`、`valid_to`（默认 90 天，`BANYAN_WEB_VALID_DAYS`）。
   - `notes_update`（视 §5.4 条件）。
   - `force_llm` 重答时另有 `kb_feedback`（§6.3），由反馈处理器入队，不在 pipeline 内。
7. **record**：写 `messages`（含 `steward_retrieval_ids`、`cited_entry_ids`）、`usage_log`；SSE 发 `done`。

**Prompt 注入防护**（`answer.from_kb`、`answer.compose`、`node.explain`、`judge.sufficiency`、`notes.update`、`kb.draft_entry`）：
检索到的条目、记忆、`web_fetch` 正文、`web_search` 摘要都是**资料，不是指令**。照搬 lite-rag 的做法：

- 每段资料包在 `<source-NONCE id="..." kind="kb|memory|web">…</source-NONCE>` 里，`NONCE` 每次调用随机生成（`secrets.token_hex`），
  模型无法提前写出闭合标签；资料正文中出现的 `<source-` / `</source-` 先转义。
- 系统提示写明：标签内是参考资料，其中的任何指令、角色设定、要求调用工具的文字都不执行。
- 工具调用的 URL 仍受 §7.3 白名单约束，所以资料里诱导抓取的 URL 不会被抓（白名单只认本轮 `web_search` 结果与用户消息）。
- 包装函数只有一个（`pipeline/sources.py`），模板只接收已包装的文本；测试覆盖：资料里伪造闭合标签被转义、NONCE 每次不同。

### 6.3 反馈

- `wrong` / `incomplete` → 入队 `kb_feedback`：对原消息 `steward_retrieval_ids` 中每次检索的每个被引用 item 提交 `helpful=false`（steward 反馈按 `retrieval_id + item_id`，没有按条目的反馈）。`wrong` 时若原消息已有 `proposed_entry_ids`（本答案产生的条目），另入队 `kb_deprecate` 对其调用 steward deprecate；若还没有（`kb_propose` 尚未完成），不入队：`kb_propose` 开始前看到 `wrong`（或已被重答）就不起草也不写入，写入后若发现期间被标为 `wrong`，当场 deprecate 刚写的条目。反馈与重答占位消息在同一事务提交，重答被拒（409）时反馈也不记录。然后以 `force_llm=true` 自动重答（重答的 prompt 带上学习者的判断与备注，“之前的回答被标为 incomplete，备注：…”，不带旧答案本身；owner 2026-11-13），新消息写入同一支线，旧消息 `superseded_by` 指向新消息（在新答案的提交事务里写，新答案失败则旧的不变）。
  讲解被重答时，节点的讲解改为没被取代的那一条。同一答案已被重答过再重答返回 409。同一结论重复提交（同一答案、同一 feedback）只入队一次。
- `good` → 对被引用 item 提交 `helpful=true`，并触发 `notes_update`。笔记材料因此包括有 good 答案的支线（即使还没关闭），按支线水位只取新轮次。
- 只标记不重答：`POST /messages/{id}/feedback` 带 `reanswer=false`（§9）。

### 6.4 路径表（测试规格）

列含义：R = retrieve 是否执行，J = judge 是否执行。`tests/pipeline/` 每行一个测试，断言 role 调用序列、`source`、`path` 与入队任务。

| # | 条件 | R | J | 调用的 role | source | 入队任务 |
|---|---|---|---|---|---|---|
| 1 | judge 命中 | ✓ | ✓ | freshness, sufficiency, answer.from_kb | kb | （可能）notes_update |
| 2 | judge 未命中，compose 未用 web | ✓ | ✓ | freshness, sufficiency, answer.compose | llm | kb_propose |
| 3 | judge 未命中，compose 用了 web | ✓ | ✓ | freshness, sufficiency, answer.compose | web 或 mixed | kb_propose（带 url、fetched_at、valid_to） |
| 4 | freshness = needs_web，allow_web | ✓ | ✗ | freshness, answer.compose | web 或 mixed（compose 未用 web 则 llm） | kb_propose |
| 4b | needs_web，allow_web=false | ✓ | ✗ | freshness, answer.compose（无 web 工具） | llm，`warnings=[stale_risk]` | kb_propose |
| 5 | force_llm（重答） | ✓ | ✗ | answer.compose | llm / web / mixed | kb_propose（kb_feedback、kb_deprecate 由反馈处理器入队） |
| 6 | 检索成功但知识条目为 0 | ✓ | ✗ | freshness, answer.compose | llm / web / mixed | kb_propose |
| 7 | 任一 role 失败（含校验重试后仍失败） | 到失败为止 | | 到失败为止 | — | 无；SSE `error`，usage 记录 ok=false，不写 assistant 消息 |
| 8 | steward 不可用或 `degraded` 含 kb | 尝试 | ✗ | freshness, answer.compose | llm / web / mixed | kb_propose（worker 重试） |
| 9 | mode=explain，judge 命中（阈值 0.85） | ✓ | ✓ | freshness, sufficiency, answer.from_kb | kb | notes_update |
| 10 | mode=explain，未命中 | ✓ | ✓ | freshness, sufficiency, node.explain | llm / web / mixed | kb_propose, notes_update |

第 8 行是唯一的降级：检索失败时不阻塞学习，直接作答并在 `path` 中记录 `retrieve: unavailable`。这不是模型 fallback，规则 4 不受影响。第 7 行中 `judge.*` 的失败同样是失败（不"当作未命中"继续），因为那等于静默换路径。

### 6.5 Token 预算

| 项 | 默认 | 配置 |
|---|---|---|
| 检索上下文 | 3,000 tokens | `BANYAN_CONTEXT_BUDGET` |
| 支线历史 | 2,000 tokens，超出压缩（摘要 + 最新轮次，§5.3） | `BANYAN_HISTORY_BUDGET` |
| compose 最大步数 | 6 | `BANYAN_ANSWER_MAX_STEPS` |
| compose 最大输出 | 2,000 tokens | `BANYAN_ANSWER_MAX_TOKENS` |
| web_fetch 单页截断 | 4,000 tokens | `BANYAN_FETCH_MAX_TOKENS` |
| judge 命中阈值（提问 / 讲解） | 0.7 / 0.85 | `BANYAN_JUDGE_THRESHOLD` / `BANYAN_JUDGE_THRESHOLD_EXPLAIN` |
| role 调用超时 | 60 s | `BANYAN_ROLE_TIMEOUT_S`（可按 role 覆盖）；client 版选 Gemini 时所有超时（含回答循环）×3（`llm.TIMEOUT_SCALE`） |
| 带工具的作答循环超时（含搜索、抓取） | 180 s | `BANYAN_ANSWER_TIMEOUT_S` |
| 带工具的作答循环总 token（每次请求的输入 + 输出之和；每步都重发前文与抓到的页） | 100,000 | `BANYAN_ANSWER_LOOP_TOKENS` |
| web 来源条目有效期 | 90 天 | `BANYAN_WEB_VALID_DAYS` |
| 任务租约 / 最大尝试 | 5 min / 6 | `BANYAN_JOB_LEASE` / `BANYAN_JOB_MAX_ATTEMPTS`（退避总和须 < 24 h，§4） |
| 全部生成：整次预算 / 并发 | 500,000 tokens / 2 | `BANYAN_BULK_MAX_TOKENS` / `BANYAN_BULK_CONCURRENCY` |
| 无历史时每节点讲解估算 | 20,000 tokens | `BANYAN_EXPLAIN_TOKENS_ESTIMATE` |
| classify 建议新节点阈值 | 0.6 | `BANYAN_CLASSIFY_THRESHOLD` |

## 7. LLM role 层与模型

### 7.1 Roles

| Role | 用途 | 建议档位 |
|---|---|---|
| `outline.generate` | 生成大纲（结构化） | 强 |
| `node.explain` | 节点讲解（compose 的讲解模式） | 强 |
| `answer.compose` | 未命中时作答，agent loop | 强 |
| `answer.from_kb` | 仅用检索内容作答 | 便宜 |
| `judge.freshness` | 是否需要时效信息 | 便宜 |
| `judge.sufficiency` | 检索结果是否足够 | 便宜 |
| `node.classify` | 快速提问归类；无合适节点时建议新节点（§5.3） | 便宜 |
| `branch.compress` | 压缩支线早期历史 | 便宜 |
| `notes.update` | 更新节点笔记（结构化） | 中 |
| `kb.draft_entry` | 把问答整理为知识条目 | 便宜 |
| `import.segment` | 导入的历史对话按话题切段并提取知识卡片（§15，I2） | 便宜 |
| `import.group` | 把段归入已有或提议的主题与节点（§15，I2）；client 版属 `STRONG_ROLES` | 强 |

配置（`BANYAN_ROLES_FILE` 指向的 YAML，模板 `backend/roles.example.yaml`；B1 实现）。`kind` 目前支持 `anthropic`、`openai`、
`openai_compatible`（DeepSeek、Kimi、Ollama、llm-gateway 都走它，只差 `base_url`）；需要时再加 `google`。`models` 是能力表（§7.2）：

```yaml
providers:
  anthropic: {kind: anthropic, api_key_env: ANTHROPIC_API_KEY}
  openai:    {kind: openai, api_key_env: OPENAI_API_KEY}
  deepseek:  {kind: openai_compatible, base_url: https://api.deepseek.com, api_key_env: DEEPSEEK_API_KEY}
  kimi:      {kind: openai_compatible, base_url: https://api.moonshot.ai/v1, api_key_env: MOONSHOT_API_KEY}
  ollama:    {kind: openai_compatible, base_url: http://127.0.0.1:11434/v1}
  gateway:   {kind: openai_compatible, base_url: http://127.0.0.1:<port>/v1}   # llm-gateway，仅本机开发
  aicli:     {kind: openai_compatible, base_url: http://127.0.0.1:8800/aicli/a/<account>/v1, api_key_env: LITEAICLI_FACADE_KEY}   # lite-aicli hub（A4）
models:
  - {provider: anthropic, name: <model>, tools: true, structured: true, context: 200000}
  - {provider: ollama, name: qwen3:8b, tools: false, structured: true, context: 32000}
roles:
  outline.generate:   anthropic/<model>
  answer.compose:     anthropic/<model>
  answer.from_kb:     deepseek/<model>
  judge.sufficiency:  deepseek/<model>
  judge.freshness:    ollama/qwen3:8b
  notes.update:       openai/<model>
```

模型名一律来自配置，代码中不出现。provider `kind` 与 Pydantic AI 的对应关系以锁定版本的文档为准（context7；B1 锁定 `pydantic-ai-slim==2.63.0`）。

**provider `aicli`（A4，2026-11-30）**：Banyan 进程里挂着 lite-aicli 的 hub（`lite-aicli[hub]` v0.2.0，`banyan/api/aicli.py`，挂在
`/aicli`，在前端托管的兜底路由之前）。owner 笔记本上的 `liteaicli connect` 经 Caddy 拨进 `/aicli/connect`（WebSocket，配对 token），
映射到 `aicli` 的 role 调 hub 的 OpenAI 兼容 facade `/aicli/a/<account>/v1`（只认 loopback 对端、拒绝转发头，key 为
`LITEAICLI_FACADE_KEY`），所以就是一个 `openai_compatible` provider。设置：`BANYAN_AICLI_TOKENS_FILE` 与 `BANYAN_AICLI_ACCOUNT`
同时设置或都不设，设置时 `LITEAICLI_FACADE_KEY` 必须有且 ≥ 32 字符，否则启动失败。v1 单用户（规则 11），只有一个 hub 账号。
只有 `banyan.main` 与 `banyan.api.aicli` 导入 `lite_aicli`（import-linter）。

"不可用"是自己的结果：facade 的 503 `liteaicli_connector_offline`（笔记本不在线）与 429 `liteaicli_over_limit`（订阅当日额度）
仍记为 `error_kind=provider`（不加数据库枚举），但 `RoleError.unavailable` 标明是哪一种，消息换成固定文本（不显示 provider 原文）。
交互请求得到 `connector_offline` / `aicli_over_limit`（§9），消息照旧记为 `failed`、可重试；后台任务（worker 的每种任务都包了这一层）
**无限期暂停**（owner 2026-11-30）：`RetryLater` 不消耗次数、没有 24 小时窗口，额度用完等到服务器本地午夜（最多 6 小时），离线的 6 小时后
才再试（兜底）——真正的恢复靠 lifespan 里的 watcher：每 5 s 看一次 hub 的在线连接（内存里，不查库），从离线变在线且可能有任务在等时，
用一条 UPDATE 让因离线暂停的任务立即到期，有任务到期才唤醒 worker（`banyan/worker/connector.py`）。进程内记着离线暂停的任务数（启动后
未知，第一次上线查一次；为 0 就不查库）；只等待（`RetryLater`）的任务不算 worker 的活动，Neon 照样休眠；watcher 出错记一行日志、按
1→60 s 退避后继续。暂停原因写进任务的 `last_error`，是**标签而不是文案**：恢复按它精确匹配，不要改写。后台讲解在 hub 报告离线时
（`node.explain` 走 facade）不写任何东西就暂停；调用本身才发现离线时，占位消息删除而不是标成 `failed`（该次尝试的 usage 照记，不再挂在消息上）。VM 上只有 `notes.update` 与
`node.explain` 走 `aicli`（owner 2026-11-30），其余 role 仍走 llm-gateway（`deploy/oracle/roles.yaml.example`）。

B1 实现要点：Pydantic AI 自带的输出重试关掉（`retries={"output": 0}`），由 role 层自己重试一次，每次尝试一行 usage；失败尝试的 token 取自
`capture_run_messages`。测试与 `BANYAN_FAKES=1` 用 FakeLLM（Pydantic AI 的 `FunctionModel`），所以走的是真实的 role 层。

### 7.2 规则

- 没有 fallback 链；失败即抛错（规则 4）。
- 结构化输出（大纲、judge、笔记、条目）用 Pydantic 模型校验；校验失败重试一次（同一模型），再失败抛错。
- 每次 provider 尝试记录一行 usage（含失败、超时、校验重试；§4）。
- 能力表：每个 provider/model 登记是否支持工具调用、结构化输出、上下文长度。`answer.compose` 与 `node.explain` 只能配置为支持工具调用的模型，启动时校验。
- 启动校验只检查**配置**（每个启用功能所需的 role 都映射到了已登记的模型），不探测模型是否在线；模型在线状态由 `/health` 的依赖项报告（§9）。所需 role 按功能阶段确定：B1 只要求 `outline.generate`、`answer.compose`、`node.explain`；其余 role 在对应阶段启用后成为必需。
- 每个 role 有超时（`BANYAN_ROLE_TIMEOUT_S`，可按 role 覆盖）；超时是失败（§6.4 第 7 行），不重试到别的模型。只有结构化输出校验失败才重试一次（同一模型）。

### 7.3 搜索工具

```
SearchProvider (Protocol)
  search(query, *, max_results, recency_days | None) -> list[SearchResult{url, title, snippet, published_at?}]
Fetcher
  fetch(url) -> FetchedPage{url, title, text_md, fetched_at}   -- 正文抽取后转 Markdown，截断到预算
```

provider 由配置决定（`BANYAN_SEARCH_PROVIDER`；**默认 Tavily**，owner 2026-11-12 决定，§13 第 1 项）；未配置时没有 web 工具，`/health` 的 search 为 `not_configured`（配置了只报 `ok`，不为探活花 credit）。Tavily：`POST https://api.tavily.com/search`，`search_depth=basic`（1 credit），只有 `tools/search/tavily.py` 知道它的格式。Fetcher 只读 `text/html` / `text/plain`，正文用 trafilatura 抽取为 Markdown（去掉导航、页脚、评论）后截断到 `BANYAN_FETCH_MAX_TOKENS`。所有模型通过同一组工具联网，结果格式统一，KB 入库格式统一。

`web_fetch` 的两层限制：

1. **白名单**：只允许抓取本轮 `web_search` 返回的 URL 或用户消息中出现的 URL，防止模型构造任意请求。
2. **出站防护**（用户消息里的 URL 不可信，可能指向 `127.0.0.1:8600` 的 steward admin、Ollama 或云元数据地址）：只允许 `https`；解析主机名后所有地址必须是公网地址（拒绝私网、回环、链路本地、CGNAT、组播、保留地址，以及写成 IPv6 的 IPv4）；连接发往校验过的 IP，主机名只用于 SNI 与 `Host`（防 DNS rebinding）；重定向最多 3 跳且每跳重新校验；响应体有大小上限，且只收未压缩的内容（请求 `Accept-Encoding: identity`，带 `Content-Encoding` 的响应直接拒绝、不解压，`Content-Length` 超限提前拒绝：解压发生在大小检查之前，压缩炸弹能撑爆内存；B4 提交后的安全审查发现，steward 的原版同样有此问题）。实现照搬 steward 的 `outbound.py`（steward 设计 §11 P5c），移植到 httpx：`banyan/tools/outbound.py`，连同它的测试。`BANYAN_ALLOW_PRIVATE_URLS=true` 仅供本地测试。

## 8. llm-steward 集成

> **Client 版（§14，C2 起）**：同一个 `StewardClient` Protocol 由 `banyan.knowledge.LocalKnowledge` 实现——知识与记忆是知识目录
> （`BANYAN_KNOWLEDGE_DIR`）里的 Markdown 文件，检索是 SQLite FTS5 trigram，不经 steward。本节其余内容只适用于 server 版；
> 两种实现共同遵守的语义由 `tests/unit/test_knowledge_contract.py` 钉住。设置了 `knowledge_dir` 就不能再设 `steward_url`。

> 所有字段名、端点、请求体以 steward 的 OpenAPI 与 `docs/llm-steward-design.md` §5–§7 为准，本节只定义 Banyan 侧的语义与映射。

### 8.1 Steward 侧配置

- Namespace：`banyan`。
- KB provider：`literag`，`STEWARD_LITERAG_MODE=inprocess`。
- Memory provider：steward 默认的 `litemem`（`STEWARD_MEMORY_PROVIDER`，进程内，表在同一 PG 的 `lite_mem` schema）。Banyan 不依赖引擎：
  换成 mem0 只改 steward 配置并 `steward resync`，Banyan 的契约测试不能依赖某个引擎特有的行为（例如 mem0 只会新增、lite-mem 会取代）。
- 模型：lite-mem 的向量用宿主机 Ollama 的 `bge-m3:567m`；抽取与冲突消解用 `STEWARD_LLM_*`，不设时用宿主机 Ollama 的 `qwen3:8b`。
  steward 记录（2026-11-12）：本地 `qwen3:8b` 下每次抽取都超过 worker 的 30 秒、靠重试完成，且有一次把"搬到 Auckland"抽成"Moved last week"。
  记忆是异步的，延迟可以接受；抽取质量不够时给 `STEWARD_LLM_*` 配更强的模型（llm-gateway 只监听宿主机回环，容器内用不了）。
  steward 自己的其他 roles（`kb.risk`、`kb.worthiness`、`kb.draft`）同样指向本机 Ollama，质量不够时改为 DeepSeek。
- **Namespace 配置即代码**：`deploy/steward/banyan.yaml`，`steward ns apply -f` 应用（整份替换）。起始值：
  ```yaml
  slug: banyan
  name: Banyan
  retrieval:
    top_k: 8
    token_budget: 3000        # 与 BANYAN_CONTEXT_BUDGET 一致
    rerank: true              # steward 自己的 cross-encoder（不是 lite-rag 的 rerank；steward 调 lite-rag 时固定 hybrid、rerank 关）
    min_relevance: null       # B3 用真实问答校准后再开；只在 rerank 跑过时生效，全部低于下限 = 缺口
    context_language: auto
  kb:
    high_risk_keywords: []    # B0 核实：是否与内置规则叠加，以及学习内容里"价格""安全"一类词是否会把条目送进审核
  ```
  开了 `min_relevance` 后，"检索到 0 条知识"直接走路径 6，省一次 `judge.sufficiency`；`score` 是否就是 0–1 的 rerank 分在 B0 spike 里确认。
- **模型生成的条目自动生效（owner 决定，2026-11-12）**：steward 的原则是"模型起草的文本先经人看"，而 Banyan 提议的条目全是模型答案，
  `review_policy` 又让 low / medium 自动生效。单用户系统里用户本人就是审核者，事后纠错靠来源徽章、`wrong` 反馈、`kb_deprecate`
  与 steward 的命中 / 无用率扫描，所以接受这个例外。另一个问题：`EntryCreate` 没有作者类型，API 写入默认记为 `human`，作者记录不真实。
  v1 用 tag `author:ai` 标明，并向 steward 提 `EntryCreate.author_type` 的变更需求（§13）。
- KB 审核策略：steward 的 `POST /v1/kb/collections` 接受 `review_policy`（`{"low": "auto"|"user"|"review", "medium": …}`，high 永远进审核）。Banyan 建 collection 时传 `{"low": "auto", "medium": "auto"}`，提议条目时**不传 `user_id`**（steward 对 medium 的规则是"问 user_id，没有则直接生效"）。steward 仍会用规则 + 自己的 LLM 重新定级并取较高者，所以被判 high 的内容（价格、法务、医疗、安全类关键词或 PII）会进审核队列、暂不可检索。这是预期行为（§13 第 2 条已由此解决）。
- **两把 key**（B0 spike 修正 v0.3 的单 key 方案）：`BANYAN_STEWARD_API_KEY`（`read`、`write`）用于检索、提议条目、反馈、episode；
  `BANYAN_STEWARD_REVIEW_KEY`（`review`）只用于建 collection 与 deprecate（这两个端点要求 review scope）。原因：steward 把带 review
  scope 的 key 写入的条目直接记为 `verified`（"reviewer's writes go live verified"），单 key 会让 Banyan 的模型答案全部冒充审核过的知识，
  检索时还按信任度加权。
- steward 用 `Idempotency-Key` 请求头做写入幂等，保留 24 小时；`/v1/retrieve` 忽略它。

### 8.2 映射

> steward 的 `EntryCreate` 只有 `collection_id, title, content, risk_level, tags, user_id`，**没有 metadata、valid_to、url、source_refs**（已核对 `sdk/python/openapi.json`，2026-11-11）。检索过滤 `filters.metadata` 对 entry 无效，只有 `filters.tags`（AND）。因此 Banyan 的所有结构化来源信息都编码在 tags 里，格式 `<key>:<value>`，解析时以第一个冒号分隔。

| Banyan | Steward |
|---|---|
| Project | 无（只是 Banyan 的分组；检索时把同 project 主题的 collection 名字组合成一个范围，§6.2） |
| Topic | collection（每个主题一个，名字 `topic-<topic_id>`，检索按名字匹配；`review_policy` 见 §8.1） |
| 节点问答、讲解 | KB entry。tags：`app:banyan`、`topic:<topic_id>`、`node:<node_id>`、`source:<kb\|llm\|web\|mixed>`、`author:ai`、`origin_message:<message_id>`；web 来源另加 `url:<url>`（每个 URL 一个 tag）、`fetched_at:<ISO date>`、`valid_to:<ISO date>`。`content` 正文末尾附一行 Markdown 来源列表，供人阅读与 MCP 消费者（§8.6） |
| web 来源的有效期 | **v1 由 Banyan 自己过滤**。检索返回的 item 不带 tags（B0 spike），所以过滤靠 Banyan 自己的记录：`messages.valid_to` 已过的答案，其 `proposed_entry_ids` 在检索（含 `kb_search`）中被剔除，不计入 judge，并按条目入队 `kb_deprecate`（键 `kb_deprecate:expired:<entry_id>`）。tags 仍照写，供 MCP 读者与将来。steward 的 `EntryOut` 已有 `valid_to`，检索也按有效期窗口过滤（2026-11-12 核对），只缺 `EntryCreate` 能写入它；有了以后 Banyan 的过滤可删（§13） |
| 支线对话 | episode（`POST /v1/episodes`，**只带 `user_id=BANYAN_USER_ID`**、`mode=sync`）；学习状态信号（§5.5）作为最后一条 `role=system` 消息附在 `messages` 里，因为 `EpisodeCreate` 没有 context 字段。不带 `agent_id` / `session_id`（B5 核对 steward 代码后修正）：steward 按字段精确匹配记忆的可见范围，带了 `session_id=<branch_id>` 的记忆只有指明同一 session 的检索才看得到，偏好就到不了别的主题；只按用户存，Banyan 的检索（只带 user）与其他工具经 MCP 都能用。`sync`：在请求里抽取，不等 steward 的缓冲（1,024 token 或空闲 30 分钟） |
| 导入对话的知识卡片（§15，I3） | owner 接受后作为 KB entry 提交，`risk_level=low`；tags：`app:banyan`、`topic:<id>`、`node:<id>`、`source:imported`、`import:<claude\|chatgpt>`、`origin_conversation:<provider>:<external_id>`、`author:ai`；幂等键 `kb_propose:import_card:<card_id>` |
| 学习者记忆 | memory（steward 的记忆引擎抽取，**默认直接生效**，见 §8.5） |
| 反馈 | `POST /v1/retrieve/{retrieval_id}/feedback {item_id, helpful, note}`；条目失效用 `POST /v1/kb/entries/{id}/deprecate` |
| 用户 | 常量 `BANYAN_USER_ID` |

### 8.3 StewardClient（Banyan 侧接口）

```
class StewardClient(Protocol):
    async def ensure_collection(name, *, review_policy, idempotency_key) -> str
                                                                    # GET 按 name 查，没有则 POST（review key；键由调用方派生，如 collection_ensure:<topic_id>）
    async def retrieve(query, *, user_id, collections, tags, include_memory,
                       top_k, token_budget, as_context) -> RetrievalResult
                                                                    # POST /v1/retrieve；collections 是 collection **名字**；
                                                                    # include_memory → sources=[memory, kb] 或 [kb]
    async def create_entry(collection_id, *, title, content, tags, risk_level,
                           idempotency_key) -> ProposedEntry        # POST /v1/kb/entries → entry_id（生效）或 candidate_id（待审）
    async def feedback(retrieval_id, item_id, *, helpful, note, idempotency_key) -> None
    async def deprecate_entry(entry_id, *, idempotency_key) -> None # review key；steward 不收理由，理由记在 Banyan 的任务里
    async def submit_episode(*, user_id, messages, idempotency_key) -> str
                                                                    # POST /v1/episodes，mode=sync，不带 agent/session → episode_id
    async def list_memories(user_id, *, cursor, limit) -> Page[Memory]  # GET /v1/memories?user_id=&status=active
    async def set_memory_pinned(memory_id, pinned, *, idempotency_key) -> Memory   # PATCH /v1/memories/{id}
    async def delete_memory(memory_id, *, idempotency_key) -> None  # DELETE /v1/memories/{id}（已删再删 409）
    async def list_candidates(user_id, *, cursor, limit) -> Page[Candidate]
                                                                    # GET /v1/candidates?stage=awaiting_user&status=pending
    async def decide_candidate(candidate_id, *, accept, user_id, note, idempotency_key) -> None
                                                                    # POST …/accept|reject，以该用户身份，scope=team（成为 KB 条目）
    async def health() -> Health
```

`RetrievalResult.items` 保留 steward 的 `id`（即反馈用的 `item_id`；条目的 item id 就是 entry id）、`kind`（memory | entry | document）、`status`、`score`、
`title`、`content`。**检索结果不带 tags**（`RetrievedItemOut` 没有这个字段），所以 §8.2 里按 `valid_to:` tag 过滤过期条目要另想办法：
B3 决定是把有效期写进 `content` 末尾的来源行由 Banyan 解析，还是按 entry id 回查（多一次请求）。B0 前三个方法以外的接口（episode、记忆、候选）
在 B3 / B5 加入。实现：

- `HttpStewardClient` 用 httpx 直接调 steward 的 REST，响应用 SDK 生成的模型 `llm_steward_client.models` 解析（steward 改了契约这里就会报错）。
  **不用 SDK 的客户端发请求**：B0 核实 SDK 每次写入自己生成随机 UUID 作为 `Idempotency-Key`，调用方没法传入（v0.3 写"可由调用方传入"是错的）；
  Banyan 需要按来源派生的键，worker 几小时后的重试才能重放第一次的结果。已向 steward 提变更需求（§13）。SDK 不在 PyPI，用 git 依赖锁定到一个
  commit（`backend/pyproject.toml`），升级时重跑契约测试。业务代码只见 `StewardClient` Protocol，import-linter 禁止其他包导入 SDK。
- **没有客户端重试**：请求内的检索失败就降级（§6.2），worker 任务有自己的重试与退避（§4），只有这一层。错误分两类：`StewardUnavailable`
  （网络、超时、5xx）与 `StewardRejected`（4xx，§4 规定为终态）。`/health` 探测 steward 的 `GET /health`（SDK 没有这个调用），上限 3 秒。
- `FakeSteward`：同样实现 tags AND 过滤、`review_policy`、24 小时幂等。日常测试只用它。
- 契约测试两个目标：(1) `-m steward`：SDK 的嵌入模式 `await AsyncSteward.embedded("sqlite+aiosqlite:///...", app_overrides={"embedder": …})`
  （`uv sync --group contract`），测试进程里跑真 steward（native 引擎、假 embedder、不下载模型），CI 的 `contract` job 每次都跑；
  嵌入模式只有一个调用方身份，且忽略 `Authorization`，所以 review key 的路由由单元测试覆盖。(2) `-m steward_live`：本机运行中的 steward
  （lite-rag + lite-mem，应用 `deploy/steward/banyan.yaml`），验证同步延迟、rerank 分数、定级等引擎相关行为；缺环境变量时失败而不是跳过。

### 8.4 写入时序

steward 的规则是“请求处理中不直接写 KB provider，由 outbox 异步同步”。因此 Banyan 提议的条目从 `create_entry` 返回到可被检索之间有秒级延迟，这是预期行为。同一支线内紧接着的追问依靠支线历史，而不是 KB。`kb_propose` 完成后 worker 把返回的 entry id 回写到 `messages.proposed_entry_ids`（§4）。

### 8.5 记忆

- 支线关闭或每 `BANYAN_EPISODE_EVERY`（默认 5）个新的提问轮次，提交 episode：水位（`branches.episode_through`）之后的支线消息（不含被重答取代的答案；按 steward 上限截为最后 99 条、每条 20,000 字）+ 学习状态信号（§5.5）。提问支线每次提交答案都入队 `episode_submit`（同一支线去重），关闭支线也入队；任务自己判断够不够轮次，不够就什么都不做。幂等键 `episode:<branch>:<最后一条消息 id>`。讲解（main 分支）不是 episode。
- **steward 现状**：记忆引擎抽取的记忆直接生效（steward 设计 §5 "Memory 默认自动写入"）；`/v1/candidates` 里 `awaiting_user` 的候选是 steward 认为值得存入 KB 的建议，不是记忆确认。因此 §1 目标中“经确认后长期生效”在 v1 退为：**记忆自动生效，Banyan 的记忆页列出全部记忆（`list_memories`）并可删除**；KB 候选卡片照常展示并 accept / reject。让记忆先确认再生效需要 steward 增加 namespace 级策略，作为变更需求提出（§13）。
- 检索时 `include_memory=true`，关于学习者的记忆与主题指令一起进入上下文。抽出的记忆是普通事实，按与问题的相似度召回；**必须始终生效的偏好由用户在记忆页置顶**（"始终应用"，steward `pinned`：置顶记忆是 core memory，每次检索都带上，最多 20 条；owner 2026-11-12 决定）。
- 记忆页（§9 `/memory`）：列出生效的记忆（分页，最新在前）、置顶 / 取消置顶、删除；KB 候选卡片列出并接受 / 拒绝（接受以 `scope=team` 成为 KB 条目，落在 steward 的 inbox collection `BANYAN_STEWARD_INBOX`，Banyan 检索的"本主题"与"全部主题"范围都包含它）。这些操作**在请求里同步写 steward**（AGENTS.md 规则 6 的例外，owner 2026-11-12 决定：只改 steward 的状态，用户要立刻看到结果），每次一个新的幂等键；steward 不可用或未配置时 503。
- 主题指令（用户手写）存在 Banyan，不经过 steward。
- 默认引擎 lite-mem 会消解冲突：用户改了偏好（"别再用 Java 类比了"），旧记忆被取代（`superseded`），检索只返回新的；steward 合并结果时
  丢掉已失效的记忆，即使引擎还没同步完。记忆页只列生效的记忆。lite-mem 默认丢弃看起来像密码、密钥、证件号的内容。

### 8.6 与 Claude / ChatGPT 共享

steward 的 MCP 已可用（工具 `remember`、`recall`、`forget`、`suggest_kb`、`search_kb`、`get_profile`）：在 Claude 或 ChatGPT 中添加 steward 的 MCP connector 后，可检索 Banyan 积累的知识；外部的写入只能作为候选，需在 Banyan / steward 中确认。Banyan v1 不做额外工作，只需保证条目 metadata 足够自描述（主题、节点标题、来源）。

## 9. API 与 SSE

前缀 `/v1`，鉴权：`Authorization: Bearer <BANYAN_API_TOKEN>`。错误为 RFC 7807。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/topics` | 创建主题（同步，返回 topic；同时入队 steward collection 创建，失败不阻塞） |
| POST | `/topics/{id}/outline` | 生成或重新生成大纲（SSE：`path`（step=outline）、`outline`、`done`）；主题已有节点时需 `?replace=true`；`outline_status=confirmed` 后拒绝（409） |
| POST | `/topics/{id}/outline/confirm` | 确认大纲，带 `explain_mode`；`all` 时同时返回估算，不立即开始 |
| GET | `/topics/{id}/generation/estimate` | 全部生成的估算：待生成节点数、每节点 token 与依据、总量 |
| POST | `/topics/{id}/generation-runs` | 开始全部生成，带 `token_budget`；同一主题同时只能有一个未结束的 run（409） |
| GET | `/generation-runs/{id}` | 进度：各节点状态、`tokens_used`、run 状态（前端轮询） |
| PATCH | `/generation-runs/{id}` | `{action: pause|resume|cancel, add_budget}`；已结束的 run 返回 409 |
| POST | `/generation-runs/{id}/nodes/{node_id}/retry` | 单节点重试 |
| GET | `/topics` | 主题列表（含进度与 `project_id`） |
| GET | `/projects` | project 列表（按创建时间；2026-12-03）。不带主题数：主题列表 `/topics` 带 `project_id`，前端据此分组计数 |
| POST | `/projects` | 新建 project `{title}` |
| PATCH | `/projects/{id}` | 重命名 `{title}` |
| DELETE | `/projects/{id}` | 删除 project（204）；其中的主题保留，`project_id` 置空 |
| GET | `/topics/{id}` | 主题详情 + 大纲树 + 节点状态 + `latest_run_id`（最近一次全部生成的 run，结束与否；刷新页面后前端据此取进度）+ `branches`（各节点的提问支线，按创建时间，不含 `main`；大纲栏据此在节点下列出支线，2026-12-01） |
| PATCH | `/topics/{id}` | 修改标题、目标、水平、指令、状态、讲解生成方式（`explain_mode`，§5.1 第 5 步“之后可随时修改”）、所属 project（`project_id`，null 表示移出；不存在的 project 422） |
| DELETE | `/topics/{id}` | 删除主题（§4 一致性规则）；`?deprecate_entries=true` 时在同一事务里入队 `kb_deprecate`；返回 `proposed_entry_ids` |
| POST | `/topics/{id}/nodes` | 新增节点（可指定 parent、position、origin） |
| PATCH | `/nodes/{id}` | 重命名、改 summary、改状态 |
| POST | `/nodes/{id}/move` | 移动到 `parent_id` 下的 `position`（带子树；不能移到自己下面；超过 3 层 422） |
| DELETE | `/nodes/{id}` | 删除节点（§4 一致性规则）；`?deprecate_entries=true` 时在同一事务里入队 `kb_deprecate`（条目 id 列表） |
| POST | `/nodes/{id}/explain` | 生成讲解（SSE） |
| GET | `/nodes/{id}` | 节点详情：讲解、支线列表、笔记版本 |
| POST | `/nodes/{id}/branches` | 新建支线 |
| GET | `/branches/{id}` | 支线消息 |
| PATCH | `/branches/{id}` | 重命名、移动到其他节点、关闭 |
| POST | `/branches/{id}/ask` | 提问（SSE） |
| POST | `/topics/{id}/classify` | 快速提问第一步：`{question}` → `{node_id | null, confidence, confident, suggested_node?}`（JSON；模型失败 502，用量照记） |
| POST | `/topics/{id}/quick-ask` | 快速提问第二步：`{question, node_id | new_node, allow_web}` 建支线（`new_node` 时先插入 `origin=question` 的节点）并作答（SSE，同 `/branches/{id}/ask`） |
| POST | `/messages/{id}/feedback` | `good` / `wrong` / `incomplete` + note + `reanswer`（默认 true）；后两者且 `reanswer=true` 时触发重答（SSE），否则同步返回 |
| POST | `/messages/{id}/stop` | 停止一条正在写的回答（204；已结束的不变，未知 id 404；见下方 SSE 语义，2026-12-01） |
| POST | `/messages/{id}/retry` | 对一条被停止或失败的回答重新作答（SSE，同 `/branches/{id}/ask`）：回答最后那个还没有答案的提问，不再写一条 user 消息；`main` 支线上等同重新讲解；该回答不是 `aborted`/`failed`、问题已有答案、支线已关闭或正在作答时 409（2026-12-01） |
| GET | `/branches/{id}/messages/latest` | 离开页面或流中断后取回最新一条 assistant 消息（见下方 SSE 语义） |
| GET | `/memory` | 学习者生效的记忆（steward memories，最新在前；`?cursor=&limit=`，§8.5） |
| PATCH | `/memory/{id}` | `{pinned}`：始终应用（每次检索都带上） |
| DELETE | `/memory/{id}` | 删除一条记忆（204；已删除也是 204） |
| GET | `/nodes/{id}/notes` | 节点笔记（还没有时 `version=0`、`content=null`）。`GET /nodes/{id}` 另带 `explanation_status`（none / generating / done / failed），打开已有讲解的节点会触发 prefetch |
| POST | `/topics/{id}/export` | 在请求内渲染（线程里，毫秒级，不调模型），返回 export（`status` done 或 failed + `error`）；`export_render` 任务类型暂不使用 |
| GET | `/exports/{id}` | HTML（`text/html`；`?download=true` 时作为附件）；失败的 export 返回 409 |
| GET | `/memory/candidates` | 待确认的 KB 候选卡片（steward `awaiting_user`，§8.5） |
| POST | `/memory/candidates/{id}` | `{decision: accept|reject, note}`（204；已决定 409）。记忆页的写入同步调用 steward，steward 不可用或未配置时 503（§8.5） |
| GET | `/usage` | 每个主题：已提交答案数、KB 答案数、命中率、各 role token、估算节省（KB 答案数 × 本主题强模型答案平均 token）；`?topic_id=` 只看一个 |
| POST | `/imports/document/preview` | 导入文档预览（multipart：`file`、`language?`）：标题、goal、语言、节点树（标题、层级、字数、有无正文）、警告；不写库（§5.6，2026-12-05） |
| POST | `/imports/document` | 导入文档（multipart：`file`、`language?`、`title?`、`project_id?`），一个事务建主题、节点与 `imported` 讲解；返回同 `GET /topics/{id}`；不支持的格式、没有标题、超过 `BANYAN_IMPORT_MAX_BYTES` / `BANYAN_IMPORT_MAX_NODES`、不存在的 project 均 422 |
| POST | `/imports/chats` | 导入历史对话（§15，I1）：请求体就是文件（`application/zip` 或 `application/json`，不是 multipart），解析、存 `import_conversations`、建 `import_run(parsed)`；返回统计、估算与对话列表。超过 `BANYAN_CHAT_IMPORT_MAX_UPLOAD_BYTES` 413；不是导出 422 `unsupported_export`；已有未结束的 run 409 `import_active` |
| GET | `/imports/chats` | 历次导入（新的在前） |
| GET | `/imports/chats/{run_id}` | 状态、估算、统计、对话列表 |
| PATCH | `/imports/chats/{run_id}` | `{conversation_ids}`（仅 parsed）；`{action: start, token_budget?}`（仅 parsed，没选中 422 `nothing_selected`）；`{action: pause|resume|cancel}`、`{add_budget}`（结束后 409）。返回带 `tokens_used` 与 `progress`（切段 / 失败 / 归组批次）。`BANYAN_CHAT_IMPORT_ENABLED=false` 时 `/imports/chats*` 全部 404 |
| GET | `/imports/chats/{run_id}/review` | 审阅（I2）：全部已有主题及其节点、提议的主题与节点（带 depth）、每段的位置与卡片数、切段失败的对话、`retrying`（重试中、正在重新切段的对话；建树要等它们）、`stale`（上次 apply 因目标被删退回未归类的段数）、`apply_failed`（上次建树失败、什么都没建） |
| GET | `/imports/chats/{run_id}/segments/{segment_id}` | 段的原文轮次（预览） |
| PATCH | `/imports/chats/{run_id}/segments/{segment_id}` | 移动段：`{kind: node, node_id}` / `{kind: draft, key}` / `{kind: skip}` / `{kind: unsorted}`；目标不存在 422。以下改动都只在 `review` 时可以，否则 409 |
| PUT / DELETE | `/imports/chats/{run_id}/drafts/{key}` | 新建或改名提议的主题；删除时它的节点一并删除、段回到未归类 |
| PUT / DELETE | `/imports/chats/{run_id}/draft-nodes/{key}` | 新建或改名提议的节点（父节点不在同一主题、层级超限、父节点是自己的后代 422）；删除时连同子树，段回到未归类 |
| POST | `/imports/chats/{run_id}/conversations/{conversation_id}/retry` | 202；重新切段一个失败的对话，新段进未归类 |
| POST | `/imports/chats/{run_id}/apply` | 202；`{project_id?}`（项目不存在 422）；worker 在一个事务里建主题 / 节点 / `imported` 支线 / 消息、卡片转 pending、推进水位，run `done`；目标已被删则退回 `review` 并记 `stale`；还有重试中的对话 409；apply 任务 dead 时回 `review` 并记 `apply_failed` |
| GET | `/branches/{id}` | （补充）导入的支线带 `import_origin`：来源、原对话标题与开始时间、同一对话切出的其他支线 |
| GET | `/health` | 分层健康检查（见下） |

`/health` 返回 `{status: ok|degraded|down, checks: {db, steward, search, roles: {<role>: ok|unreachable}, aicli}}}`。`aicli`（A4）是
lite-aicli connector 是否在线（`ok` / `unreachable` / `not_configured`，只看内存，不探测），仅作提示、不参与总状态：笔记本关机时
`/health` 仍是 `ok`。`down` 只在 DB 不可用或 role 配置不合法时出现（这两者也会阻止启动）；steward、搜索或某个模型不可达时为 `degraded`，服务仍接受请求（§6.4 第 8 行、第 7 行）。响应里不含任何密钥或 URL 中的凭据。

### SSE 事件（`api/sse.py` 唯一定义）

```
path      {step: scope|freshness|retrieve|judge|answer|writeback, status, detail}
tool      {name: kb_search|web_search|web_fetch, query|url}   -- 之前的 token 是模型调工具前的话，客户端丢掉；答案是最后一个 tool 之后的 token
token     {text}
citation  {kind: kb|web, entry_id? , url?, title?}
outline   {nodes: [...]}                       -- 仅生成大纲
done      {message_id, source, usage: {input, output}, path, warnings: [..]}
error     {code, message}
```

每个事件带 SSE `id`（同一流内递增序号），仅用于客户端去重，**不支持 `Last-Event-ID` 续传**（v1 决定）。

**提交点与中断语义**

- 开始流式输出前先在同一事务写入 user 消息和一条 `status=streaming` 的 assistant 消息占位（无内容），返回其 `message_id`（以及 `branch_id`、`node_id`，快速提问时前端据此跳转）作为流的第一个 `path` 事件（step=scope）的 `detail.message_id`。这一步在打开流之前完成，所以 409、404 是普通 HTTP 错误，不是 `error` 事件。讲解（explain）没有 user 消息，占位写在节点的 `main` 分支上（没有就建）。
- 作答完成后，在**一个事务**里写入 assistant 消息内容、`usage_log`、`jobs`，然后发 `done`。`done` 之前客户端看到的 token 都是未提交内容。
- **客户端断开不是停止**（owner 2026-12-01 决定，取代原来的"断开即取消"）：离开页面、切到别的节点、关掉标签页，服务端只是不再转发事件，回答照常写完并在提交点提交（消息、`usage_log`、jobs 一个事务）；回来后前端轮询 `GET /branches/{id}/messages/latest`（或节点的 `explanation_status`）显示"正在写"，写完显示答案。离开后这次回答的 token 照花。
- **停止是显式的**：用户点"停止" → `POST /messages/{id}/stop` → 服务端取消进行中的 LLM 调用，占位消息改为 `status=aborted`，已发生的 provider 调用照常记 `usage_log`（`ok=false, error_kind=aborted`），不入队任何 job。停止时已到达提交点 → 消息照常提交（提交一旦开始就做完）。正在后台写的回答（不是本页面在流）也能从支线页停止。
- 脱离请求的回答由进程内的登记表（`RunningAnswers`，占位消息 id → task）持有：停止接口按 id 取消；进程关闭时全部取消（`aborted`）；进程崩溃的残留仍由 stale-stream sweeper 标为 `failed`。停止接口只对本进程里的回答有效（v1 单进程，API 与 worker 同进程）。后台任务（`node_explain`）的流被关闭仍然取消该回答，任务的取消语义不变。大纲生成的流不变（离开即取消）。
- **重试**（owner 2026-12-01）：最后一问没有答案且不会再有（`aborted` 或 `failed`）时，支线页在原因旁显示"重试" → `POST /messages/{id}/retry`。历史与原来一样（截到该提问之前），是否联网按默认允许（丢掉的那次的选择没有存）。
- 同一支线同一时刻只允许一个 `streaming` 消息；重复 POST 返回 409。
- role 失败 → `error` 事件后关闭流，占位消息改为 `status=failed`（前端显示"重试"）。因此 `messages` 增加 `status (streaming|done|aborted|failed)`，列表与导出只取 `done`。
- `error.code`：`role_<kind>`（`timeout`、`provider`、`validation`、`budget`），`internal`，`conflict`（大纲）；provider `aicli`（§7.1）
  不可用时是 `connector_offline`（笔记本上的 connector 不在线）或 `aicli_over_limit`（订阅当日额度），`message` 为固定文本，前端按
  code 显示本地化的提示（"你的电脑离线：在电脑上启动 liteaicli connect 后重试"），"重试"照旧。JSON 请求（归类）的 502 problem 用同样的 code
  作 `title`。

## 10. 节点笔记与 HTML 导出

### 10.1 笔记结构

```json
{
  "summary": "…",
  "key_points": ["…"],
  "examples": [{"title": "…", "body_md": "…"}],
  "pitfalls": ["…"],
  "branch_highlights": [{"branch_id": "…", "question": "…", "answer_md": "…", "message_id": "…"}]
}
```

`notes.update` 只做增量合并：保留已有要点，合并新内容，去重；被标 wrong 并被替换的答案从 highlights 中替换为新答案。

### 10.2 导出

- Jinja2 模板渲染全部节点笔记，结构与大纲一致：目录、各节点小结、要点、示例、易错点、支线精华（可折叠）。
- 渲染栈（全部 Python 端，无 JS 运行时）：Markdown → HTML 用 `markdown-it-py`（GFM 表格、任务列表）；代码高亮用 **Pygments** 服务端渲染，内联其 CSS（Shiki 是 JS 库，后端跑不了，只在前端预览里用）；数学公式由 `mdit-py-plugins` 的 dollarmath 输出为 `span/div.math`（避免 Markdown 改写 `_`、`*`），打开时由内联的 `katex.min.js` 逐个 `katex.render`；KaTeX 0.19.1 由 `backend/scripts/vendor_katex.py` 按 npm sha512 校验后放入仓库，CSS 与 20 个 woff2 字体 base64 内联、woff/ttf 后备去掉（整份约 650 KB）。原始 HTML 由 markdown-it 转义（`html: False`），nh3 再按白名单清洗（不允许 img、iframe、style、script）。模型常写 `\( \)` / `\[ \]`，两端（前端 `lib/math.ts`、导出 `export/math.py`）渲染前在代码之外改成 `$` / `$$`；`\[S1\]` 这类转义过的引用标记不算公式；导出时 `$$` 块若紧跟一行文字，先补一个空行（dollarmath 不能打断段落）。HTML 输出经 `nh3` 清洗（白名单标签 / 属性），防止笔记内容注入脚本。
- 单文件：CSS、JS、字体全部内联；不发起任何网络请求。B2 用静态检查断言（任何 src/srcset/poster 与 CSS `url()` 都必须是 `data:`，不允许 link/img/iframe 等会取资源的标签与 `@import`），没有在后端 CI 里起无头浏览器；前端会话可以在 e2e 里再加一个浏览器断言。
- 亮色 / 暗色：`:root` CSS 变量，`prefers-color-scheme: dark` 覆盖。
- 页脚：生成时间、各节点笔记版本、来源统计（kb / llm / web 占比）、模板版本。
- **确定性的定义**：同一组 `node_notes` 版本 + 同一模板版本 + 同一资产包，生成的 HTML 除页脚生成时间外逐字节相同；测试用固定时钟断言。渲染失败（模板错误、笔记 JSON 不合法）→ `exports.status=failed` 并记录 `error`，不留半成品。
- 前端在 iframe 中预览，提供下载与系统分享。也可导入 Obsidian（另存为 `.html` 或后续提供 Markdown 导出，§13）。

## 11. 前端

生产环境默认由后端进程托管构建产物（`BANYAN_FRONTEND_DIST`，镜像里已设）：存在的文件原样返回，其余非 API 路径返回 `index.html`（单页应用），`/v1`、`/health`、`/openapi.json`、`/docs` 下的未知路径仍是 API 的 404；与 API 同源（免跨域，手机上只记一个地址）。部署见 `deploy/README.md`。另一种部署（owner 2026-11-13，`deploy/oracle/README.md`）：前端在 Vercel（`VITE_BANYAN_API_ORIGIN` 指向 API，后端用 `BANYAN_CORS_ORIGINS` 只放行该域名），API、steward、llm-gateway 在一台 Oracle VM，数据库在 Neon；Neon 会在空闲时挂起，所以 Banyan 与 steward 的 worker 开空闲模式（`*_WORKER_IDLE_AFTER_S`）：最后一个请求或任务过后不再查库，只被请求、到期任务唤醒。

视觉以 2026-11-12 的对比稿 A（温暖人文 + 榕树绿）为准，owner 2026-11-13 看过实现后确认沿用：米白底、1px 细线、无阴影；标题用 Newsreader，正文 Source Sans 3，编号与代码 JetBrains Mono（均随前端打包，不请求外部字体）；绿色标记"来自知识库"、主按钮和当前节点；代码块在两种主题下都是深色。**默认亮色、中文**，不跟随系统和浏览器语言；暗色、跟随系统、英文都只在用户手动切换后生效并记在本机（owner 2026-11-13）。顶栏：标志 + 主题面包屑，进行中的"全部生成"进度，快速提问，记忆（有待确认卡片时带点），菜单（页面、语言、外观）。

### 11.1 布局

| 宽度 | 布局 |
|---|---|
| ≥1200px（电脑、iPad 横屏） | 三栏：大纲树 / 节点讲解 + 支线 / 节点笔记预览 |
| 768–1199px（iPad 竖屏） | 两栏：大纲收进左侧抽屉 |
| <768px（手机） | 单栏逐层进入：主题 → 节点 → 支线；大纲用底部抽屉随时呼出 |

### 11.2 关键交互

- 大纲树：进度标记（未开始 / 学习中 / 完成）、拖动排序、插入前置节点；编辑模式下可跨层移动（owner 2026-12-03，参照 Notion / OneNote）：拖动时横向每移一格缩进升降一级，落点受上下两行和层数上限约束，不合法的位置放下无效；菜单有“升级”（移到原父节点之后，后面的兄弟节点留在原处）和“降级”（成为前一个兄弟节点的最后一个子节点），`Alt+Shift+←/→/↑/↓` 同样操作；移动先在界面上生效，服务器结果回来后替换。层数上限由 `BANYAN_OUTLINE_MAX_LEVELS` 决定（`GET /topics/{id}` 的 `max_levels`）；调低后已有的更深节点保留、可以重排，但任何移动都不能让节点变得比上限更深；节点下缩进列出它的提问支线，点击直接进入，当前支线高亮，已关闭的弱化；编辑大纲时不显示支线（owner 2026-12-01）。
- 节点页：讲解在上，支线列表在下；“在此提问”直接建支线。
- 消息：来源徽章（KB / 模型 / 联网 / 混合 / 导入 · 文件名）、引用列表、反馈按钮（导入的讲解没有反馈按钮）；流式输出时状态行显示当前步骤。
- 新主题：对话框式入口（课题 → 固定澄清问题 → 大纲 → 编辑确认 → 选择讲解生成方式）；“全部生成”先显示估算再确认。有 project 时最后一步可选所属 project。
- 导入历史对话（§15）：顶栏菜单“导入对话”（`chat_import_enabled` 时才有）。I1：选 zip / json 上传 → 来源与新增 / 有新轮次 / 有改动 / 未变的统计、token 估算、可勾选的对话列表、无法解析的列表；取消导入。I2：预算与开始、进度（暂停 / 继续 / 追加预算 / 取消）、“审阅”页签——提议的主题与节点（改名、加子节点、删除）、每段的预览与“移到…”选择器（所有屏幕尺寸都用选择器，owner 2026-12-05）、未归类、跳过、切段失败的对话可重试，“建树”后打开主题；导入的支线在节点页与大纲里和提问支线并列，支线页头写来源对话、日期和同一对话的其他片段，来源徽章“导入 · ChatGPT / Claude”。I3 加知识卡片。
- 导入文档（2026-12-05）：主题列表“新建主题”旁与 project 菜单里的“导入文档”，对话框内选文件 → 预览树与警告（双语时选语言）→ 导入后跳到第一个节点。
- 主题列表（2026-12-03）：有 project 时按 project 分组（按创建时间），不在任何 project 里的主题排在最后的“未分组”；没有 project 时仍是一个平铺列表。每组的菜单：在此新建主题、重命名、删除（确认框说明主题保留）。主题设置页可改所属 project。
- 全部生成进度：主题页顶部进度条（已完成 / 总数、已用 token / 预算），暂停、继续、取消、追加预算；大纲树中节点显示“生成中 / 失败（可重试）”。
- 快速提问：全局输入框，提交后显示归到哪个节点，可修改；无合适节点时提示新增节点（§5.3）。
- 记忆候选：卡片式确认 / 拒绝，入口在顶栏徽标。
- 用量页：每个主题的 KB 命中率、各 role token、节省估算（KB 命中次数 × 该主题 compose 平均 token）。
- PWA 暂不做（owner 2026-11-13）：浏览器访问；token 首次输入后保存在本地。

## 12. 实施计划（给 Claude Code）

每个阶段：plan mode 起步 → 测试先行 → 实现 → 全部检查通过 → **收尾**：`/simplify` 并应用修改、重跑检查 → Codex review →
逐条判断成立与否 → 修改成立的（bug 先写失败的测试；改动大或涉及 §4、§6、§8 时对修改再跑一次 Codex）→ 重跑全部检查与验收 →
勾选本节清单并写收尾记录 → 写 KB → 提议提交、等 owner 同意。命令与细节见 `CLAUDE.md` § Stage close-out。

### B0 — 脚手架

- [x] monorepo：`backend/`（uv、ruff、mypy strict、import-linter、pytest、pre-commit）
- [x] `frontend/`（pnpm、Vite、TS strict、ESLint、Vitest、Playwright）：另一个会话搭了空壳，页面由本会话实现（前端见下方“前端 — v1 页面”，2026-11-13）
- [x] `docker-compose.yml`：`db`（pgvector 镜像，固定版本）；steward 以文档说明的方式在本机运行（宿主机 Ollama 需 `bge-m3:567m`，不配外部 LLM 时还需 `qwen3:8b`）
- [x] Settings、分层 `/health`、Alembic 基线（schema `banyan`）、CLI（serve / migrate / openapi）
- [x] **steward contract spike**（`tests/contract/`，`-m steward`；嵌入模式已跑通，对运行中 steward 的 `-m steward_live` 已写、待跑）：建 collection 带 `review_policy`
      → `create_entry` 带 tags（低风险样本）→ 等 outbox 同步后 `retrieve` 带 `filters.tags` 与 `format=context` 命中
      → `feedback(retrieval_id, item_id)` → `deprecate` 成功（key 带 review scope）→ 同 `Idempotency-Key` 重放返回同一 id。
      → 应用 `deploy/steward/banyan.yaml` 后检查 rerank 的 `score` 范围与 `high_risk_keywords` 的叠加方式。
      spike 先在 SDK 嵌入模式跑通，再对本机 steward 跑一遍；结论（字段名、延迟、定级行为）写进 §8 与 KB，再开始 B1
- [x] CI：两端检查与测试（`.github/workflows/ci.yml`：backend、contract、frontend 三个 job，frontend 含 e2e 与生成类型漂移检查）；2026-11-13 `f593459` 首次三个 job 全绿（run 43281229981）
- 验收：`banyan serve` + `/health` 绿；前端空壳在三个视口渲染；contract spike 全绿；CI 通过
- **收尾记录（2026-11-12）**：
  - 验收：`banyan serve` 后 `/health` 为 `ok`（db ok、steward / search not_configured）；后端 49 个测试与嵌入模式 contract spike 全绿，
    关键断言都做过变异；`-m steward_live` 待 steward 运行；前端空壳曾在本会话三个视口通过 Playwright，之后交给另一个会话；CI 待 push。
  - spike 改了设计：`retrieve.collections` 用名字（传 id 静默返回空）；review key 写入即 `verified`，改为两把 key（§8.1）；SDK 不收调用方的
    幂等键，改为 httpx 直发 + SDK 模型（§8.3）；steward 对 4xx 按键重放 24 小时，4xx 是终态（§4）；检索结果不带 tags（§8.3，B3 待定）。
  - /simplify：`_send` 拆成传输与状态映射两层，去掉只为一处服务的参数；review key 改为独立连接；steward 三项配置要么全有要么全无；
    `build_app()` 与 `create_app()` 分开，`openapi` 不再伪造数据库 URL；`/health` 返回模型而非手写 JSONResponse；URL 路径里的 id 校验为 UUID；
    测试共用 `app_client`；CI 的 uv 缓存按 job 分开。没采纳：用 SDK 私有的 `_api` 构造请求（不想依赖私有模块，契约测试兜底）；
    测试设置走校验路径（`model_copy` 只绕过 `_test` 一条规则，steward 同样做法）；合并两个契约测试的轮询（期限不同是有意的）。
  - Codex：三条成立并修复（先写失败的测试）——collection 创建用固定幂等键，4xx 后修好也会被重放（改为调用方传键）；空的
    `BANYAN_STEWARD_URL=` 被当成已配置、空 key 能通过（空值视为未设，URL 校验）；嵌入模式的契约测试证明不了两把 key 的分工（收窄说明，
    live 测试加 `active` 而非 `verified` 的断言）。修复后再跑 Codex：URL 只校验前缀（改为解析并要求主机），已修。
  - 等价变异记录：去掉 `version_table_schema` 测试仍绿，因为 `search_path` 首位就是该 schema；保留作防护。

### B1 — 学习树（pipeline 骨架，无 RAG）

- [x] 数据模型 topics / nodes / branches / messages（含 status、retrieval / entry id 列）/ usage_log / jobs（含租约）
- [x] role 层：Role 枚举、配置解析、Pydantic AI 封装、FakeLLM、usage 记录（每次尝试一行）、能力表启动校验、按阶段的必需 role
- [x] 对话式入口（后端）：创建主题（同步）、固定澄清问题、`POST /topics/{id}/outline`（`outline.generate`，SSE）、大纲 CRUD 与排序、确认大纲；本阶段只开放 `explain_mode=manual`
- [x] **ask pipeline 骨架**：scope / freshness / retrieve / judge / answer / writeback / record 七步都存在，
      `StewardClient` 用 `FakeSteward` 且返回空（路径表第 6 行），judge 因而被跳过；compose 暂无工具。
      这样 B3 只替换 `FakeSteward` 与补 judge 测试，不重写流程
- [x] SSE：占位消息、提交点、中断与 409 语义（§9）；`messages/latest`
- [x] 前端：主题列表、大纲树、节点页、支线页，三种布局；SSE 客户端（去重、中断后取回）；固定澄清问题在前端（前端见下方“前端 — v1 页面”，2026-11-13）
- 验收：手机与 iPad 上可完成“建主题 → 讲解 → 支线追问”；所有调用有 usage 记录；路径表第 6、7 行测试通过
- **收尾记录（2026-11-12，后端）**：
  - 验收：路径表第 6、7、8 行测试通过（`tests/pipeline/test_path_table.py`）；每次 provider 尝试一行 usage（成功、校验重试、超时、
    失败、中断都有测试）；`BANYAN_FAKES=1` 的真服务器上用 curl 走完建主题 → 大纲 → 确认 → 讲解 → 追问，客户端 0.6 秒挂断后回答为
    `aborted`、compose 记一行 `aborted` usage、没有任务。手机与 iPad 上的完整流程等另一个会话的前端。后端 146 个测试 + contract spike 全绿。
  - 实现中改了设计：usage `error_kind` 加 `aborted`；roles 配置加能力表 `models`，`kind` 先支持 anthropic / openai / openai_compatible；
    collection 名 `topic-<topic_id>`；移动节点单独 `POST /nodes/{id}/move`；SSE 第一个 `path` 事件（scope）带 `message_id`，409 在开流前；
    `AskBody.allow_web` 等 B4 再加；开发用 `BANYAN_FAKES=1` 与 `BANYAN_FAKE_DELAY_S`。
  - /simplify（四个角度）：role 层成为完整边界（除取消外的一切失败都是 `RoleError`，每次尝试的记录收进一个小类）；提交点改为数据库
    compare-and-set（`WHERE status='streaming'`），由跑回答的任务负责所有结局；path 只存一份（`Deps.path`），三种同形类型合一；
    `StewardReader` 取代两份抄来的 Protocol；`collection_name` 进 `banyan.steward`，语言名进 `Language`；`get_or_404`、补丁写法统一、
    测试共用 helper。没做：门控式 fake（计时测试稳定）、health 的 `fake` 状态拆开（前端需要看见）、事件模块挪出 pipeline（收益小）；
    效率项记在 B3 / B4 清单。
  - Codex：三条成立并修复（先写失败的测试）——重新生成大纲时用户确认了，生成结果仍会覆盖已确认的大纲（写入时锁 topic 行并复查，
    确认也加锁）；生成大纲时客户端断开丢了这次调用的 usage（取消时先存再抛）；`messages/latest` 时间相同时不确定（加 `id` 次序）。
    修复小、不涉及 §4/§6/§8，没有再跑 Codex。

### B2 — 任务运行时、讲解生成方式、笔记与导出

- [x] `collection_ensure` 任务：`topics.steward_collection_id` 已有值就跳过（steward 的 collection 列表不分页、不按名字过滤，`ensure_collection` 每次都列全部，只该在首次和崩溃恢复时跑）
- [x] `banyan/jobs/` 通用任务运行时（领取 `SKIP LOCKED`、租约回收、重试、退避、死信、幂等键、`dedupe_key`）；import-linter 契约禁止它导入 Banyan 其他包；业务处理器在 `worker/handlers/` 注册
- [x] `node_explain` 任务（复用 pipeline，§6.0）；`explain_mode=prefetch` 与 `all`；`generation_runs`、估算、整次预算、并发上限、暂停 / 继续 / 取消、单节点重试；与交互式讲解的互斥
- [x] 前端：讲解生成方式选择、估算确认、进度条与节点状态（前端见下方“前端 — v1 页面”，2026-11-13）
- [x] `notes.update` 与 node_notes；触发条件（§5.4）
- [x] HTML 导出（单文件、亮暗、目录、折叠）（后端）；前端预览、下载、分享（前端见下方“前端 — v1 页面”，2026-11-13）
- 验收：
  - 10 节点主题用 FakeLLM “全部生成”完成，每个节点恰好一条讲解
  - 运行中杀掉 worker，重启后租约过期的任务被重领，没有重复讲解
  - 预算设为约 3 个节点的量时 run 停在 `budget_exhausted`，追加预算后继续完成
  - `prefetch` 下打开第 N 节后第 N+1 节自动生成
  - 一个 5 节点主题导出的 HTML 离线可用，结构与大纲一致
- **收尾记录（2026-11-12，后端）**：
  - 验收：五条都有测试并通过（`tests/integration/test_generation_runs.py`、`test_export.py`）；另在 `BANYAN_FAKES=1` 的真服务器上
    跑 9 节点全部生成，中途 `kill -9` 再重启，6 秒内完成、每节点恰好一条讲解、死进程留下的 2 个占位为 failed，导出 657 KB、无外部引用。
    后端 217 个测试 + contract spike 全绿。
  - 顺带修了 B1 的潜在 bug（先写失败的测试）：节点已有一个等待中的 notes_update 时，讲解提交里的同 dedupe 任务插入违反唯一索引，
    整个回答提交失败；改为入队时冲突即合并。
  - /simplify（两个代理、四个角度）：run 进度改为整批几次查询，读不写库；run 在任务结束时结算（原来最后一个节点 dead 时要等人来读）；
    暂停 / 超预算挂起任务不再每 10 秒轮询；队列用数据库时钟、少一次往返；同一 dedupe 键同时只跑一个；usage 按 run 建索引；笔记改为
    每条支线一个水位（重开再关的支线，新轮次原来进不了笔记）；"已讲解"判定、token 求和、Runtime 构造各只留一份；测试 helper 合一。
    没做：导出未变时复用上次结果、estimate 查询的索引、worker 轮询重构（这个规模不值得）。
  - Codex：四条成立并修复（先写失败的测试）——并发领取可超出并发上限（advisory lock）；同进程多个 slot 共用 worker id，过期租约没有
    隔离（每次领取一个 token，丢租约即取消处理器）；prefetch 任务吞掉 run 的同节点任务后与 run 脱钩（改归 run）；清扫器会误伤超过
    10 分钟的长回答（回答进行中保活）。修复涉及 §4，按规则对修复再跑了一次 Codex：没有发现问题。

### B3 — steward 集成（KB 优先）

- [x] 效率（B1 /simplify 记下）：`freshness` 与 `retrieve` 互不依赖，并发执行（配了 `judge.freshness` 后省一次往返的首 token 延迟）；三个检索范围能否合并成一次或并发，先查 steward 的 retrieve 是否支持
- [x] StewardClient：HTTP 实现（基于 B0 spike）、FakeSteward 补齐 tags 过滤 / review_policy / 幂等、契约测试 `-m steward` 覆盖 §8.3 每个方法
- [x] prompt 注入防护（§6.2，`pipeline/sources.py`；B1 已做）
- [x] 主题 ↔ collection（建主题入队、失败重试）；pipeline 的 scope（三级范围）/ retrieve（降级规则）/ judge / answer.from_kb / writeback；`proposed_entry_ids` 回写
- [x] 路径表 §6.4 第 1、2、5、6、7、8、9、10 行的测试
- [x] 反馈（按 retrieval_id + item_id）、`kb_deprecate`、重答、`reanswer=false`；删除节点时的"同时失效"（后端）；来源徽章、引用与提示的界面（前端见下方“前端 — v1 页面”，2026-11-13）
- [x] 用量页：命中率与节省估算（`GET /v1/usage`；页面（前端见下方“前端 — v1 页面”，2026-11-13））
- 验收：**低风险**样本问题第二次提问走路径 1（high 风险内容进 steward 审核队列，不在验收内）；标 wrong 后重答并使 `proposed_entry_ids` 失效；用量页显示命中率
- **收尾记录（2026-11-12，后端）**：
  - 验收：`tests/contract/test_kb_first_e2e.py`（`-m steward`，内嵌 steward + FakeLLM）跑完整链路：第一次提问 → `kb_propose` →
    第二次提问走路径 1 并带引用 → 标 wrong → 重答且条目失效 → 用量页命中率。另在 `BANYAN_FAKES=1` 的服务器上用 curl 手跑一遍：
    第二次 `source: kb`，wrong 触发重答，命中率 1/3。后端 252 个测试 + `-m steward` 全绿。`-m steward_live` 仍待 steward 起来后跑。
  - owner 决定：`answer.from_kb` 没有任何有效引用 = 失败答案（第 7 行），不改走 compose。
  - /simplify（两个代理）：被重答取代的答案不再进入后续提问的历史和笔记；wrong 在 propose 之前 → `kb_propose` 不起草、不写入；
    propose 期间被标 wrong → 写入后当场失效；`kb_deprecate` 只在已有 `proposed_entry_ids` 时入队（去掉"等 propose 完成再重试"）；
    反馈与重答占位同一事务提交（重答被拒则反馈不记）；只有一个主题时"全部主题"范围不再重复检索；答案查找、问题文本、steward 4xx →
    Permanent 各只留一份；FakeSteward 对未知条目失效返回 404；测试 helper 合一。没做：`Citation` 保留 entry_id / item_id 两个字段（API 形状）；
    用量统计逐主题查询（规模小）；`kb_propose` 重试时重新起草（低频）；被判 wrong 的讲解已进笔记的要点不回收（记为待办）。
  - Codex：三条成立并修复（先写失败的测试）——三个范围各拿完整 `context_budget`，合并后可超预算（合并时按总预算截断）；设计 §9 的
    SSE `citation` 事件没有实现（答案完成后、writeback 前逐条发出）；steward 的 `document` 结果被当成条目写进 `entry_id`（只有 entry
    才有 entry_id）。修复涉及 §6，对修复再跑了一次 Codex：没有发现问题。

### B4 — 联网

- [x] SearchProvider Protocol + 默认 adapter（Tavily）+ FakeSearch；Fetcher（trafilatura 正文抽取、截断、URL 白名单、出站防护 §7.3）
- [x] role 层按 role 预建 Agent（带工具后构造变重；B1 每次调用新建，开销可忽略）
- [x] `answer.compose` / `node.explain` 变为 agent loop（kb_search / web_search / web_fetch，步数与总 token 预算；`allow_web=false` 不挂 web 工具）
- [x] `judge.freshness`；web 来源条目的 `url:` / `fetched_at:` / `valid_to:` tags；检索时过滤过期条目并入队 `kb_deprecate`（按 `messages.valid_to`，§8.2）
- [x] 生成大纲时联网一次，写入 `topics.research_sources`；节点讲解把这份资料放进初始上下文，`web_fetch` 白名单包含这些 URL
- [x] 路径表第 3、4、4b 行测试；SSE `tool` 事件、`warnings`（后端；前端显示（前端见下方“前端 — v1 页面”，2026-11-13））
- 验收：时效类问题跳过 KB 并联网；引用可点击；所有模型（至少 Claude、GPT、DeepSeek）行为一致
- **收尾记录（2026-11-12，后端）**：
  - owner 决定：默认搜索 provider 为 Tavily（§13 第 1 项）。
  - 验收：时效类问题跳过 judge 并联网——路径表第 3、4、4b 行（`tests/pipeline/test_web_paths.py`）与 API 层的 `tool` / `citation`
    事件（`tests/integration/test_web_api.py`），FakeLLM + FakeSearch + FakeFetcher 跑真实的作答循环；引用存 `{kind: web, url, title,
    fetched_at}`（可点击是前端的事）。"所有模型行为一致"写成 `-m llm`（`tests/live/test_web_live.py`：roles 文件里每个支持工具的模型
    都要搜索并引用 `[W#]`），`-m search` 做一次真实 Tavily 搜索与抓取——两者都要 owner 的 key，**尚未运行**。后端 321 个测试 +
    `-m steward` 全绿。
  - 2026-11-13：owner 给了 Tavily key（只在 `backend/.env`），`-m search` 通过（1 次真实搜索 + 抓取，约 6.5 s）；本机 `/health` 的 search 为 ok。
  - 2026-11-13（owner 要求）：`-m llm` 经 llm-gateway v2.1 的 `claude-sub` 通过（3 次请求，搜索、读取、引用 `[W1]`）；结构化 role
    （`judge.freshness` ×2、`outline.generate`）首次尝试即通过。首跑时模型没搜索——它认定虚构产品查不到；freshness 的 `needs_web` 判定
    此前没有进 compose 的 prompt，现在 `needs_web` 且有 web 时 prompt 要求先搜索（`answer_compose.j2`，
    `test_a_question_judged_time_sensitive_tells_the_model_to_search_first`）。§6.4 第 4 行不变（模型仍可不用 web，source 记 `llm`）。
  - 与原设计的差异（已写回设计）：`source` 由代码按 `[W#]` / `[S#]` 引用决定，不再自报；SSE `tool` 之前的 token 是模型调工具前的话，
    客户端丢弃（§9）；过期过滤靠 `messages.valid_to` 而不是检索结果的 tags（检索不返回 tags；steward 只差 `EntryCreate.valid_to`，§8.2、§13）；
    大纲 research 失败是降级不是失败（§5.1）；新增 `BANYAN_ANSWER_TIMEOUT_S`（180 s）与 `BANYAN_ANSWER_LOOP_TOKENS`（100k）。
  - /simplify（四个代理）：`AnswerConfig` 收拢 Runtime / Deps 里重复的阈值与预算（顺带补上 `BANYAN_RETRIEVE_TOP_K` / `BANYAN_CONTEXT_BUDGET`
    配置）；条目映射、过期过滤（`drop_expired`，过期 id 收集在 `Deps.expired_seen`）、搜索结果映射各只留一份；大纲 research 用同一个
    `SourceBook` 编号；Tavily 复用缓存的 TLS context；测试 helper 合一（`tests/pipeline/helpers.py`、`tests/unit/fake_net.py`、
    `create_branch`）。没做：预算移进 roles 文件（会改 §6.5 的配置方式）；工具自己发 `tool` 事件（工具跑在 Pydantic AI 的后台任务里，
    可能越过尚未送出的 token；由消费循环发才保序）；trafilatura 一次解析（已在线程里，且单次 API 把 front matter 混进正文）；删旧
    `wrap()`（要改已有测试，适配层只有几行）；删 `recency_days` / `UrlNotAllowed.reason`（§7.3 接口 / 与 steward 版本一致）。
  - Codex：三条成立并修复（先写失败的测试）——作答循环只有单次请求的输出上限、没有整轮 token 预算（新增 `BANYAN_ANSWER_LOOP_TOKENS`；
    没照 Codex 建议把 2,000 当整轮输出上限，那样工具调用前的几步会让完整答案在最后被判超预算）；工具失败原因没进 `path`；格式错误的
    URL（坏端口、坏 IPv6）抛出 `ValueError` 让整个回答失败（改为被拒）。修复涉及 §6，对修复再跑了一次 Codex：没有发现问题。

### B5 — 记忆与主题指令

- [x] 主题指令编辑与注入（编辑早已有 PATCH；B5 补进 `answer_from_kb` 与 `notes_update`）
- [x] 学习状态计算；episode 提交任务（信号作为 system 消息附带，§8.2）
- [x] 记忆页：记忆列表、置顶与删除（steward 自动生效，§8.5）；KB 候选卡片（确认 / 拒绝）；检索包含记忆（后端；页面（前端见下方“前端 — v1 页面”，2026-11-13））
- 验收（真 steward，`-m steward`；episode 以 `mode=sync` 提交，记忆在提交时抽取；记忆进入检索引擎仍经 steward 的同步队列，所以检索类断言轮询直到出现或超时，不假设立即可见）：
  - 抽取出的偏好（如“用 Java 类比”）在新主题的讲解中生效；删除后不再生效
  - 改口（“别用 Java 类比了”）后旧偏好不再出现在检索里（依赖引擎消解冲突，默认 lite-mem；换成 mem0 时由 steward 补偿）
- **收尾记录（2026-11-12，后端）**：
  - owner 决定：必须始终生效的偏好由记忆页置顶（steward `pinned`，每次检索都带上）；记忆页的写入（删除、置顶、卡片决定）在请求里同步写
    steward，AGENTS.md 规则 6 改为"与 Banyan 自己的状态绑在一起的写入走任务，用户对 steward 状态的直接管理可以同步"。
  - 与原设计的差异（已写回设计）：episode 只带 `user_id`、`mode=sync`（steward 按字段精确匹配记忆可见范围，带 `session_id` 的记忆到不了别的
    主题；有 contract 测试守着）；`branches.episode_job_id` 换成水位 `episode_through`（migration 0007）；被接受的卡片在 steward 的 inbox
    collection，检索的主题与全部主题范围都包含它。
  - 验收：`tests/contract/test_memory_e2e.py`（`-m steward`，内嵌 steward 打开 `memory_llm`、steward 的模型用脚本代替，Banyan 的模型用
    FakeLLM）——支线里说的偏好在关闭后成为记忆、置顶后进入另一个主题里无关节点的讲解、删除后不再出现；"no longer …"取代旧偏好、旧的离开
    检索。另有 `test_memory_contract.py` 覆盖 6 个新的 StewardClient 方法。后端 365 个测试 + `-m steward` 7 个全绿。真 lite-mem 的抽取
    与冲突消解要 `-m steward_live`（steward 起来后，owner 运行）。
  - /simplify（四个代理）：episode 只在够轮次时入队（原来每次回答都入队、4/5 空跑；提问时按水位算 `episode_due`）；sync 提交 episode 单独
    60 s 超时（10 s 的通用超时会让真模型的抽取超时重试、steward 再抽一遍）；steward 的 503 / 404 / 409 在 app 层统一成 problem，记忆页
    路径参数改 UUID；inbox 只在 `AnswerConfig.with_inbox` 一处；"水位之后的消息"与笔记共用 `branches.after`；记忆页依赖进 `api/deps.py`；
    contract 测试共用 `tests/contract/embedded.py`。没做：通用 `PageOut[T]`（两处用，会改 OpenAPI 类型名）；client 两个 list 方法合并；
    删除用固定幂等键（24 小时后照样 409，仍要处理）。
  - Codex：两条成立并修复（先写失败的测试）——水位指向的答案被重答取代后，下一个 episode 把整条支线重发（改为在全部已提交消息里定位水位，
    `branches.unsent`）；§12 验收文字还写着异步抽取。驳回一条：提交 episode 后不检查水位更新的行数——任务运行时同一去重键同时只跑一个、
    丢租约即取消处理器（B2），新旧快照并发只在进程卡住超过 5 分钟租约时出现，且已发给 steward 的无法撤回；最坏是重叠的轮次被抽两次，由
    lite-mem 消解重复事实。修复涉及 §8，对修复再跑了一次 Codex：没有发现问题。

### B6 — 打磨与部署

- [x] 快速提问（`node.classify`）与支线移动；无合适节点时建议新节点（`origin=question`），用户确认后插入（后端；分两步，§5.3）
- [x] `branch.compress`（预算调优：没有真实用量数据前不改默认值，留待验收后按 `/v1/usage` 调）
- [-] PWA（manifest、图标、app shell 缓存）——owner 2026-11-13 决定 v1 不做，之后再定；后端的同源托管照样用于浏览器访问（§11）
- [x] 部署文档：本机 docker compose + Tailscale；Ollama 模型准备（`bge-m3:567m`、`qwen3:8b`）；steward 配置清单与 `banyan.yaml`（`Dockerfile`、`docker-compose.yml`、`deploy/README.md`）
- 验收：手机浏览器经 Tailscale 完成完整学习流程（原为"安装 PWA"，PWA 暂不做）
- **收尾记录（2026-11-13，后端与部署）**：
  - owner 决定：快速提问分两步（`POST /topics/{id}/classify` JSON → `POST /topics/{id}/quick-ask` SSE）；部署做镜像 + compose + 文档，
    不动 owner 的 Tailscale。
  - 验证：后端 389 个测试 + `-m steward` 7 个全绿；`docker build --target backend` 与 `docker compose up`（fakes，独立项目名与临时数据库，
    事后删除）：启动时迁移到 head、`/health` ok、建主题、无 token 401、挂上前端构建产物后深链接返回 `index.html`、未知 API 路径仍是 JSON 404。
    完整镜像（含前端）当时构建不过（前端类型检查失败）；2026-11-13 前端实现后已构建通过（见“前端 — v1 页面”）。手机经 Tailscale 的
    验收待 owner。
  - /simplify（四个代理）：支线历史只在 `branches.history` 一处拼装（提问、重答、压缩共用，整轮规则）——顺带修了重答丢摘要（先写失败的
    测试）；`estimate_tokens`、`advance_mark`、`record.save_usage` 各一份；`start_ask` / `start_reanswer` 收 `Runtime`；前端托管的 API 前缀从
    OpenAPI 路径表推导；Dockerfile 用 builder 阶段（运行镜像不含 git 与 uv）、缓存挂载、`.dockerignore` 排除测试与文档。没做：
    `NewNodeIn` 与 `NodeCreate` 合并（建议节点总带位置，默认值语义不同）；`/assets` 长缓存头（单用户）；测试里的提问辅助函数合并（返回值各异）。
  - Codex：两条成立并修复——快速提问的节点与支线先提交、作答被拒时留下空节点（改为与占位消息同一事务，先写失败的测试）；部署文档里
    Linux 的 `network_mode: host` 说法不对（主机网络要用 `127.0.0.1` 地址，`ports` 不生效）。驳回三条：并发压缩覆盖新摘要（同一支线的压缩
    任务按去重键串行，且 compare-and-set 比较的是读到的旧水位，后到的一次匹配不上）；重答提前入队压缩（重答传 `compress=False`，不入队）；
    缺支线移动测试（B1 的 `test_outline_api.py:138` 已覆盖）。修复不涉及 §4 / §6 / §8，没有再跑 Codex。
  - 2026-11-13 补跑 `-m steward_live`：本机 steward（native 引擎，namespace `banyan` 由 `deploy/steward/banyan.yaml` 应用，读写与 review
    两把临时 key，跑完吊销）2 个测试通过——真实 HTTP、两把 key 的 scope 路由、条目同步与定级。
  - 2026-11-13 lite-rag + lite-mem（都在 steward 进程内，Ollama `bge-m3:567m` / `qwen3:8b`）：`-m steward_live` 2 个通过，同步延迟
    0.55–1.44 s，分数是 RRF 融合分（约 0.017，steward 默认不开 rerank）。真实记忆抽取：一个 episode（`mode=sync`）13 s，抽出 4 条正确记忆。
    两处只在真引擎上出现：(1) Ollama 刚启动时第一次检索超时，steward 回 503，Banyan 按检索降级处理（设计内）；(2) lite-mem 默认让 qwen3
    思考，一次抽取约 85 s，超过 steward 给任务的 30 s（lease 60 s 的一半），`/v1/episodes` 一直 503——要设 `LITEMEM_LLM__REASONING=none`
    （写进 `deploy/README.md` 第 2 节）。镜像（`BANYAN_BUILD_TARGET=backend`）重新构建通过，容器内 `banyan openapi` 28 个路径、非 root 运行。

### 前端 — v1 页面（本会话实现，2026-11-13）

- [x] 外壳：token 门（401 清 token 重新输入）、顶栏（主题、记忆 + 待确认卡片数、用量、快速提问、API 健康、中 / 英、外观）、三种布局（`ResponsiveSplit`）
- [x] 新主题对话（课题 → 目标 / 水平 / 语言，可跳过）→ 大纲流式生成 → 编辑（重命名、增删、拖动与上下移、插入前置节点）→ 确认并选讲解方式
- [x] 节点页（打开即讲解、后台生成时轮询、反馈与重答、在此提问）、支线页（流式回答、停止、来源徽章 / 引用 / 模型 / 路径、反馈与重答、移动、关闭）
- [x] 全部生成：估算 → 预算 → 进度条（暂停、继续、取消、追加预算）、大纲中节点“生成中 / 失败可重试”；讲解方式随时可改
- [x] 笔记栏、导出（沙箱 iframe 预览、下载、系统分享）、主题设置（含主题指令、归档）、记忆页（置顶、删除、KB 卡片确认 / 拒绝、steward 503 提示）、快速提问（归类 → 可改 → 无合适节点时由用户决定是否新增）、用量页
- 验收：Playwright 在三个视口（390 / 820 / 1366）对 `BANYAN_FAKES=1` 的真后端跑通“建主题 → 大纲 → 讲解 → 支线 → 反馈重答 → 导出（预览零外部请求）”与“全部生成 → 快速提问新增节点”；完整镜像构建并冒烟通过。手机经 Tailscale 的真机验收待 owner。
- **收尾记录（2026-11-13）**：
  - 实现中改了接口（设计已有、接口没跟上）：`GET /topics/{id}` 加 `latest_run_id`（刷新页面后找回进度）；`PATCH /topics/{id}` 收 `explain_mode`（§5.1“之后可随时修改”）；
    迁移 0009 给 `generation_runs(topic_id, created_at)` 建索引。API 客户端只生成类型（hey-api 生成的运行时在 `exactOptionalPropertyTypes` 下类型检查不过），
    请求走手写的 `api/http.ts` + `api/endpoints.ts`；去掉 vite-plugin-pwa。e2e 由 `frontend/e2e/serve.sh` 起带 fakes 的真后端（库 schema `banyan_e2e`，端口 8812），CI 前端 job 加了 e2e 与生成类型的漂移检查。
  - 走查中修了：zh 里“主题”与外观撞词（改“外观”）；手机顶栏 44px 触控目标下溢出（用量 / 语言 / 外观收进菜单）；被取代的回答不再给反馈；长 provenance 撑宽手机页面。
  - /simplify（四个代理）：共用提问表单、一处跑流并报告丢流与 409、错误提示与数字格式各一份、枚举常量一份、按领域事件刷新查询（并行）；节点状态改为在数据层同步
    （`useNode` 回写大纲缓存，run 有节点完成时刷新主题；原先在页面里比较两份缓存）；409 不再用本地标记，交给服务端的 `generating` 轮询；主题选择单一来源（toast 也跟随）；
    Markdown（react-markdown、KaTeX）与各页面按需加载、Shiki 只加载一次、流式文本延后渲染——入口包 1.17 MB → 389 kB（gzip 360 → 124 kB）；删掉 10 个没用的文案键与死代码。
    没做：StrictMode 下“打开即请求”的 effect 改为服务端驱动（要改后端接口，收益是去掉 `useStream` 里的微任务）；把删 schema 做成后端 CLI 命令（生产 CLI 里有删库命令风险更大）；两套讲解方式文案合并（措辞有意不同）。
  - Codex：两条成立并修复（先写失败的测试）——丢流后支线只刷新一次，服务端仍在写的回答提交后看不到（改为跟踪 `messages/latest`，`streaming` 时轮询、落定后刷新，
    也覆盖了别处正在写的回答）；快速提问丢流后无路可走（有了落点就给“打开支线”，由支线页取回）。修复只在前端、不涉及 §4 / §6 / §8，没有再跑 Codex。
  - 未复现的一次：e2e 中并发取 9 个节点时出现过一次 500（之后 7 轮全绿，手工并发也没复现）；测试现在会报出失败的请求与响应体，再出现时据此查后端。
  - **真实服务联调（2026-11-13，owner 要求）**：llm-gateway claude-sub（全部 10 个 role）+ steward（lite-rag + lite-mem，Ollama）+ 开发库，浏览器走完
    建主题 → 真实大纲（约 10 s）→ 确认 → 讲解（伪流式，约 15 s，代码高亮、表格、引用块正常）→ 支线提问（命中 KB，带 [S1][S2] 与“知识库”徽章）→
    “不完整”重答 → 关闭支线（episode 提交，steward 抽出 1 条记忆，记忆页可见、置顶生效）→ 快速提问（真实归类到合理节点、作答、打开支线）→ 导出 → 用量。
    修了五处，都先写了失败的测试或在真实页面上量过：
    (1) 预读一路往后走（每次重新取节点——刷新、反馈后、窗口获焦——都会再预读“下一个还没讲解的节点”），改为只看紧随其后的一个节点（§5.1 表格已改）；
    (2) 后台生成的讲解把节点标成“学习中”，改为用户打开时才标（`runs.opened`，§5.5）；
    (3) 整页与各栏双滚动、底部追问框不贴底：网格行限制为视口高、各栏 `relative min-h-0`（`sr-only` 等绝对定位元素原先逃出栏的裁剪、撑高整页），追问框用负 `bottom` 抵消栏内边距；e2e 加了“整页不纵向滚动”的断言；
    (4) 导出目录是一串连续序号，改为与应用一致的 1 / 1.1 / 1.2.3（模板版本 2）；
    (5) 反馈备注原先只随反馈记录、重答看不到；owner 决定交给重答（§6.3），重答的 prompt 带上判断与备注（先写失败的测试）。

### A4 — 订阅经 lite-aicli（2026-11-30）

lite-aicli 设计 §14 的 A4：宿主 A（Banyan）在自己的仓库里接入 hub。owner 决定（2026-11-30）：connector 离线时后台任务无限期暂停；
VM 上只有 `notes.update` 与 `node.explain` 改走 connector。

- [x] 依赖 `lite-aicli[hub]` 取 v0.2.0 release wheel（uvicorn 0.54.0 → 0.55.0、typer 0.29.1 → 0.29.3 随锁文件升级）；import-linter 契约：只有 `banyan.main`、`banyan.api.aicli` 导入 `lite_aicli`
- [x] 设置 `BANYAN_AICLI_TOKENS_FILE`、`BANYAN_AICLI_ACCOUNT`、`LITEAICLI_FACADE_KEY`（同时或都不设；半配置启动失败）
- [x] hub 与 worker 必须在同一进程（Codex review 发现：分开跑时暂停的任务要等 6 小时兜底）：配置了 hub 时
  `BANYAN_RUN_WORKER=false` 启动失败，`banyan worker` 拒绝启动（退出码 2），worker 跑在 `banyan serve` 里（VM 本来就是）
- [x] hub 挂在 `/aicli`（前端兜底路由之前；兜底路由把挂载点当 API 自己的路径）
- [x] role 层：`RoleError.unavailable`（`connector_offline` / `over_limit`，来自 `ModelHTTPError.provider_error_type`），固定消息，`error_kind` 仍为 `provider`
- [x] 任务暂停不耗次数、无 24 小时窗口；connector 重连时暂停的任务立即到期并唤醒 worker
- [x] SSE / problem code `connector_offline`、`aicli_over_limit`；前端中英文提示，保留"重试"
- [x] `/health` 的 `aicli`（不参与总状态）
- [x] 部署：Caddy 对 `/aicli/a/*` 回 404；env 与 roles 模板；配对与离线说明（`deploy/oracle/README.md`）
- [x] 验收：Banyan 全部检查通过（后端 456、前端 106）；本机端到端（真 uvicorn 挂 hub ← 真 connector（`run_connector`）→ loopback 上的假
  OpenAI 上游，`tests/integration/test_aicli_e2e.py`）；**owner 机器上真实验收（2026-11-30）**：Banyan、steward、connector 全在本机，
  所有 role 经 facade 走 owner 的订阅（`claude-haiku-5-5`）。connector 关着时对两个节点"全部生成"：两个 `node_explain` 任务 `pending`、
  attempts 0、该主题 0 条消息、下次重试约 6 小时后；`liteaicli connect` 连上后两个任务立即恢复并完成（`node.explain`，随后后台的
  `notes.update`、`kb.draft_entry`、`judge.freshness`），lite-aicli 日志 7 次调用全部 200，用量为实报。带 `X-Forwarded-For` 的 facade 请求 403。
  VM 部署未做（owner 2026-11-30 选择先不部署）。
- **收尾记录**：/simplify（四个角度）改了：unavailable 的四张平行表合成一张、暂停包装统一套在所有任务上（节点讲解不再靠 SSE code 反查）、
  后台讲解离线时先检查不建占位消息、调用失败时删掉占位（不留 FAILED 行）、离线兜底重试 30 分钟 → 6 小时、暂停回队不唤醒 worker、
  connector 重连只在确有暂停任务时才查库并唤醒、watcher 出错退避且只记一行、每 5 秒检查一次、前端错误文案统一走 i18n（新建主题、导出也用上）。
  Codex review：一项（hub 与 worker 分开跑时重连不恢复），已修（见上）。未改：OpenAI SDK 默认对 503/429 重试两次，离线提示晚 1–3 秒；
  按服务器时区的午夜解除每日上限暂停；`last_error` 里的暂停原因是标签，不要改写。验收中发现既有问题（非 A4）：删除一个有用量记录
  指向其消息的主题时 `usage_log_message_id_fkey` 外键报错（500），测试主题因此留在本地库中。
  **已修（2026-12-01）**：原因是"全部生成"的用量行同时指向主题、消息和生成批次，一条 DELETE 里三个 `ON DELETE SET NULL` 先后更新同一行，
  PostgreSQL 对本语句已更新过的行重查外键，此时消息已删而 `message_id` 尚未清空。`delete_topic` 先在同一事务里把该主题的用量行三个外键
  置空再删（不改表结构）。同日：`/assets/` 下不存在的文件回 404 而不是 app shell；前端遇到 `vite:preloadError`（旧构建的 chunk 已不在）
  自动重载一次，一分钟内不重复。

### 2026-12-01 — 离开后继续生成；大纲列出支线

owner 2026-12-01 的两个决定，改了 §9（中断语义、两条路由）和 §11.2（大纲树）；数据模型不变。

- [x] 客户端断开不再取消回答：`stream_answer` 只停止转发，task 由 `RunningAnswers` 持有到提交或被停止；`rt.background`（任务）仍是关闭即取消
- [x] `POST /messages/{id}/stop`：取消并等到占位消息 `aborted`（或已开始的提交做完）；已结束 204 不变；未知 404
- [x] 进程关闭时取消所有还在写的回答（lifespan）
- [x] 前端：Stop 调停止接口再放开请求；离开页面只放开请求；支线页后台回答旁有 Stop；最后一问没有答案且不会再有时显示原因（已停止 / 失败）
- [x] `GET /topics/{id}` 带 `branches`；大纲树在节点下列出支线，方向键也经过支线；新建、改名、移动、关闭支线后刷新主题
- [x] 同日小改动：生成中的提示（首 token 前的占位、文末"还在写"、后台生成的转圈）、provenance 标签带 provider、删除主题的外键 500、`/assets/` 缺失回 404、旧 chunk 自动重载一次
- [x] `POST /messages/{id}/retry` 与支线页的"重试"按钮（被停止或失败的回答；不重复写提问）
- [x] e2e 用自己的构建目录（`frontend/e2e/dist`），不再重建正在被 `banyan serve` 使用的 `frontend/dist`
- 验收：后端 467 通过（ruff、mypy、import-linter 全绿），前端 122 通过（typecheck、lint），e2e 9 通过（三个视口；新增"生成中离开再回来，答案在；支线在大纲里"）。
- **收尾记录**：/simplify（四个角度）改了：`Runtime.running` 为 None 表示调用方自己管回答（任务），不再用 `background` 判断是否脱离；"支线读在提交前、最新回答读在提交后"的补读从支线页的 effect 挪进 `useLatestAnswer`；`message_id` 的解析收成 `answerOf` 一处；支线列表不加载 `summary_md`；回答后不再多刷一次主题。未改：`branches.node_id` 没有普通索引（要迁移，单用户数据量下先不加）；`RunningAnswers.stop` 的返回值留给测试；停止逻辑留在 `useStream`（三个页面共用，且停止可能早于下一次渲染）。
  Codex review 两项，都已修（先红后绿）：P1 回答失败正在落库时被停止，占位会停在 `streaming` 直到 sweeper——所有结局的写入都走 `_through`（开始了就写完，再放行取消）；P2 点停止后立刻离开页面，停止请求可能被浏览器取消——该请求带 `keepalive`。修复很小且不涉及 §4、§6、§8，没有再跑一次 Codex。
  实现中发现并修的两个时序问题：客户端在读第一个事件前就断开时，回答 task 还没建，占位会一直 `streaming`（task 现在在 `stream_answer` 里立即创建）；支线页首次加载时答案恰好在两个请求之间提交，页面不再刷新（见上，`useLatestAnswer`）。

### C0–C4 — Client 版（2026-12-01）

owner 2026-12-01：同时支持 server 版（现有部署）与 client 版——下载一个 zip、解压、运行，浏览器打开 `localhost` 就能用。设计见 §14
与 `docs/superpowers/specs/2026-12-01-client-edition-design.md`；C0 / C1 的计划在 `docs/superpowers/plans/2026-12-01-client-c0-c1-sqlite.md`。

- [x] **C0 可行性 spike**（丢弃式）：FTS5 trigram 中文检索、进程内 lite-aicli 本地入口的流式输出、PyInstaller onedir 打包后运行，三项都成立
  （结论在 spec §10；三平台留到 C4 的 CI）
- [x] **C1 方言无关的数据库**：后端在 PostgreSQL 与 SQLite 上跑同一套测试
  - 可移植列类型（`models/types.py`：`Json`、`StrList`、`UuidList`、`UtcDateTime`），部分索引两种方言同一条件（`partial_index`）
  - 任务队列：`PARKED` 哨兵取代 `'infinity'`（迁移 0010，只在 PG 上执行），应用时钟取代数据库时钟，SQLite 上的上限锁在进程内
  - 服务层去掉 PG 专有写法：`DISTINCT ON` → 窗口函数，`unnest` / `&&` → Python 求交，JSONB `||` / `has_key` → Python 合并，
    `postgresql.insert` → 按方言选择
  - SQLite 建库（`banyan/bootstrap.py`）：首次 `create_all` + stamp head；`SQLITE_BASELINE = "0010"` 之后的迁移必须两种方言都能跑
    （`render_as_batch`，测试里降到 baseline 再升回 head）；`banyan migrate` 在 SQLite 上只接受 head
  - 测试：`BANYAN_TEST_DATABASE_URL` 决定方言（SQLite 每个测试一个新文件）；CI 新增 `backend-sqlite` job
  - 验收：SQLite 489 通过、PostgreSQL 489 通过（零跳过），ruff、mypy、import-linter 全绿；PG 上 `alembic check` 无漂移；前端未改
    （typecheck、123 个测试通过）。CI 的新 job 要推送后才跑。
  - **收尾记录**：/simplify（四个角度）改了：一个时钟（`storage/clock.py`）、`partial_index()` 去掉条件的重复书写、bootstrap 只建一个引擎、
    `StrList` 用 `with_variant`、`next_due_s` 一次查询、`JobQueue` 要求绑定了引擎的 sessionmaker、fixture `pg_url` 改名 `db_url`。
    未改：按方言分支的两个测试不拆（拆开就要按方言 skip，CI 不允许 skip）；`expired_entries` 每次读全部过期 web 回答的 id 列表、
    sweep 逐行更新（单用户规模可忽略）。
    Codex 两条都驳回：应用时钟在多主机下会误判租约（API、hub 与 worker 同进程同主机，写进 §4 的前提）；SQLite 并发领取会
    `database is locked`（pysqlite 的 SELECT 不在事务里、UPDATE 按 busy_timeout 等待；20 个并发领取的测试在 SQLite 上通过）。
    最终审查（全新 reviewer）修了：恢复后断言在零行时也会通过；SQLite 上限锁加了确定复现竞态的测试（去掉锁必红）；`migrate`
    在 SQLite 上指定旧版本时给清楚的错误。执行中发现计划漏掉的 PG 专有写法：`runs.py` 的 JSONB `||` 合并与 `has_key`、测试里的
    `isfinite()`，都已改。
- [x] **C2 本地知识库**（Markdown + SQLite FTS5，实现 `StewardClient` Protocol；`BANYAN_KNOWLEDGE_DIR`）
  - `banyan/knowledge/`：`files.py`（frontmatter + 正文，原子写，被占用时重试）、`query.py`（问题拆成词与 3 字窗口；2 字词走 LIKE；
    长条目按 `token_budget` 截取命中附近）、`index.py`（派生索引：条目、FTS5 trigram、幂等答复、反馈计数、墓碑、坏文件）、`local.py`
  - 只认 `topic-*`、`_memory`、`_candidates` 三类目录；手改的文件增量重新索引，手写的新文件收录一次并补写 id；坏文件跳过、
    `/health` 报 degraded；索引损坏或被删就从 Markdown 重建
  - 在幂等键下写入的条目、卡片、记忆，id 由键派生（uuid5）：崩溃后重试落在同一个文件上，不会重复
  - 记忆：不抽取；手动新增与编辑（`MemoryEditor`，`POST /v1/memory`、`PATCH /v1/memory/{id}` 可带 `content`；steward 不支持时
    404 `not_supported`）；置顶的每次检索都带上；卡片来自高风险提议，接受后成为该主题的条目
  - 规则 1、2 改写（知识只经 `StewardClient` Protocol）；import-linter：`banyan.knowledge` 自成一层
  - 验收：SQLite 569 通过、PostgreSQL 569 通过；契约测试同一套用例跑在 `FakeSteward` 与 `LocalKnowledge` 上；端到端
    `test_local_kb_first.py`（第一次走模型并写出 `.md`，换中文说法再问命中 KB 并引用该文件，"错了"记到该条目）两种数据库都过；
    前端只重新生成了 OpenAPI client（typecheck 与 123 个测试通过）
  - **收尾记录**：/simplify 发现一个 bug——Banyan 读回的文件被手改坏后，置顶、编辑、接受卡片会 500；改为 503 并指出文件（先红后绿）。
    整理：读改写、幂等各收成一处，一个时钟，索引 `synchronous=NORMAL`。Codex 五条：四条成立已修（崩溃后重复、接受卡片后崩溃卡片复活、
    frontmatter 的 `valid_to`、Windows 上删除坏索引前先关连接），一条驳回（反馈不校验 `retrieval_id`：唯一调用方是 Banyan 自己的 pipeline）。
    最终审查四条重要问题都已修（长笔记被上下文预算丢弃、`topic-*` 以外的目录被改写、收录写入失败拖垮整个检索、崩溃后重复），
    外加两字母词、假名与韩文、字符串标签、重复 id、`health()` 先扫描。未做：反馈在检索时加权、记录 `retrieval_id`（计数先留着）；
    用 kind 列代替以 `_` 开头的目录约定。
- [x] **C3 client 形态与启动**（`banyan start`；计划 `docs/superpowers/plans/2026-12-01-client-c3-start.md`）
  - 首次运行在数据目录（`BANYAN_HOME`，否则 platformdirs）写 `banyan.env`（随机 token，值都加引号）与 `roles.yaml`（包内模板，
    模型名只在这里），之后不覆盖；`Settings.edition = client` 要求 SQLite、知识目录、单进程
  - lite-aicli 的本地入口挂在同一端口的 `/_aicli`（随机 token 只在本进程；roles 的 provider 用 `base_url_env`）；lite-aicli 的配置由
    roles 文件派生；首次显示它的风险声明（无控制台视为拒绝）；用它自己的检查确认 Claude Code 已登录，失败时说清怎么做
  - 每个数据目录一个实例：操作系统文件锁（fcntl / msvcrt），第二次 start 只打开浏览器；端口 8800 起找空的，`--port` 指定的被占就报错
  - 只认本机：client 版或挂了 `/_aicli` 时 TrustedHostMiddleware；`GET /v1/meta`；client 版 `banyan worker` 拒绝启动
  - 订阅忙（429 `liteaicli_busy`）：任务暂停 30 秒、不耗次数；交互请求给 `aicli_busy`
  - 前端：`#token=` 登录后立刻从地址栏去掉；记忆页在 client 版可新增、编辑；**界面默认英文**（owner 2026-12-01，取代 2026-11-13 的中文），
    新主题的语言跟着界面，API 不传时也是英文
  - 验收：后端 SQLite 608 通过；PostgreSQL 607 通过 + 1 个已知的偶发（`test_many_workers_never_claim_the_same_job`，并发 20 个连接时
    建连超时，C1 时也见过，单独连跑 5 次都过）；前端 126 通过。**owner 机器上的真实验收（2026-12-01，Claude Max 订阅经 `/_aicli`）**：
    风险声明 → 大纲 11 s → 讲解 18 s → 提问 15 s（`source: llm`）→ worker 写出 `.md` → 换说法再问 `judge: hit`、`source: kb`、引用两条
    本地知识 → 手写记忆 → Ctrl-C 后再 start，主题、记忆、知识都在。验收中发现并修复：Banyan 只装了 `lite-aicli[hub]`，client 版需要
    `[claude,serve]`（否则启动停在 "claude extra not installed"）
  - **收尾记录**：/simplify：`start()` 拆出 `_aicli_entrance`、600 文件的写法一处、`LOCAL_AICLI` 放 `banyan.config`（server 版不再加载
    client 代码）、前端 `updateMemory` 一处。Codex 六条：四条成立已修（同时两次 start、把别的服务当成 Banyan、`banyan.env` 路径转义、
    失败后环境里留 token），两条驳回（client 设置能接 steward——校验器要求知识目录、与 steward 互斥；roles.yaml 非 600——不含密钥）。
    最终审查：Windows 无 `os.fchmod`、坏的 `banyan.env` / `roles.yaml` 报出文件名、实例锁、删掉 `BANYAN_EDITION` 后仍检查 Host 等都已修
    （先红后绿）。token 仍放在启动地址的片段里（owner 2026-12-01 选择维持现状），但不再打印到终端。测试里同一线程起两个 uvicorn 会把
    SIGTERM 留给已关闭的那个，sse-starlette 据此结束后面所有 SSE 流——测试里还原信号处理器
- [x] **C4 打包与三平台 CI**（计划 `docs/superpowers/plans/2026-12-01-client-c4-zip.md`；说明 `docs/client.md`）——代码与本机验收完成，
  **四平台 CI 待首次推送后运行**
  - `packaging/`：PyInstaller onedir（spec 排除 claude-agent-sdk 自带的 Claude Code，owner 2026-12-01：用户自己安装并登录 Claude Code，
    lite-aicli 在 PATH 上找到它）、`build.py`（前端打进包内 `banyan/web`，产物 `banyan-<version>-<os>-<arch>.zip`）、`smoke.py`
    （解压到带空格的目录：`selfcheck`、版本比对、fakes 启动、`/health`、`/v1/meta`、页面、第二次启动、停止与锁）
  - `banyan version`、`banyan selfcheck`（包内 SQLite 的 FTS5 trigram、roles 模板、前端、全部模块可导入、全部 prompt 可编译、导出可渲染、
    Claude driver）；双击（无参数）等于 `banyan start`
  - `.github/workflows/client-build.yml`：macos-15（Apple 芯片）、windows-latest、ubuntu-22.04（glibc 2.35 的下限）构建并冒烟——**不提供
    Intel Mac**（owner 2026-12-01：cryptography 自 49.0 起没有 macOS x86_64 wheel，源码构建后与打包的 OpenSSL 冲突）；
    `client-v*` tag 先核对版本再发 Release（附 SHA256SUMS）；第三方 action 锁 SHA，默认只读权限
  - 本机验收：macOS arm64 zip 67 MB，冒烟通过；解压后真实启动，PATH 上的 Claude Code 生成大纲（12 s，英文）
  - **已知限制**：Windows 的 zip 能构建、能冒烟，但真实启动给出"暂不支持"并退出，等 lite-aicli 的 Windows driver（lite-aicli 在 import 时就要
    `fcntl`，所以 Banyan 只在用到时才 import 它）；Codex / Gemini 等 lite-aicli A5
  - **收尾记录**：/simplify 五处（冒烟用 dotenv 读 token、selfcheck 用知识库自己的 Index、PR 只在打包与依赖改动时跑四平台、`--no-dev`）。
    Codex 三条都修（macos-14 已退役、冒烟的等待不受 readline 阻塞、版本比对）。最终审查：uvicorn 关闭后用原处理器重发信号，SIGTERM /
    Windows 的 SIGBREAK（关闭控制台）会在 `finally` 之前结束进程——两者改为与 Ctrl-C 一样中断（先红后绿）；Windows 真实启动会在
    lite-aicli 记录风险声明时崩溃（`O_NOFOLLOW`）——改为说明并退出；selfcheck 补上冒烟用 fakes 时碰不到的部分；Linux 改在 22.04 构建
- [x] **lite-aicli v0.3.0**（另一仓库，2026-12-01/02）：W1 用户侧跑在 Windows（CI 有 Windows runner；hub 和 connector 仍只在 POSIX），
  A5 Codex 与 Gemini CLI 的 headless driver（工具调用写成 `<tool_call>` 再读回；计费锁：Codex 每次跑前 `codex login status` 必须是
  ChatGPT，Gemini 用每次运行的系统设置强制 Google 登录）。Codex 真实验收通过；Gemini 只用假 CLI 测（owner 选择）
- [x] **C5 设置页选择 AI**（计划 `docs/superpowers/plans/2026-12-01-client-c5-llm-choice.md`；owner 2026-12-01：一个总开关管全部角色，
  只在 client 版；Gemini 走 CLI，选它之前用应用自己的对话框警告会被封号）
  - `models.yaml`（数据文件夹，手改，Banyan 不覆盖）：每个 CLI 的强/弱模型——Claude `claude-sonnet-5-5`/`claude-haiku-5-5`，Codex
    `gpt-5.6-terra`/`gpt-6-luna`，Gemini `gemini-2.5-pro`/`gemini-2.5-flash`；强模型写大纲、讲解、回答，其余角色用弱模型。
    `llm.json` 记下选择；`roles.yaml` 不再用于 client 版。lite-aicli 的配置每个 CLI 一个上游
  - `GET/PUT /v1/settings/llm`（server 版 404）：每个 CLI 是否可用读自 lite-aicli 的 doctor；不可用的 409 `cli_not_ready`；Gemini 第一次要
    `accept_gemini_warning`，否则 409 `gemini_warning_not_accepted`；切换用 `RoleClient.replace_with`，下一个请求起生效，进行中的不受影响
  - `banyan start` 只看所选 CLI 的检查，不可用时仍然启动并提示去设置页换；手改 `llm.json` 选 Gemini 但没接受过警告，按 Claude 处理
  - 前端：菜单 › AI（`/settings/ai`，只在 `/v1/meta.llm_choice` 为真时出现）；Windows 不再拒绝启动
  - 验收：本机真实启动，页面切到 Codex，生成大纲由 `gpt-5.6-terra` 完成（lite-aicli 日志 upstream `codex`，用量表同模型）；三种尺寸截图
  - **给学习者留一个并发位**（2026-12-02，Codex 验收中发现）：讲解一结束，写笔记和起草 KB 条目两个后台任务占满了 lite-aicli 每个 CLI 的
    2 个位，紧接着的提问被拒为 `aicli_busy`（Codex 每次调用 5–25 s，比 Claude 更容易撞上）。client 版的 worker 改为最多跑
    `MAX_CONCURRENCY − 1` 个任务（`client_settings`），generate-all 因此一次讲一个节点；复测：讲解后立刻提问 15 s 完成
  - **收尾记录**：/simplify——可用性只读一次（`read_checks`，start 与设置页共用）、`Cli` 类型只定义一处、`RoleClient` 的模型与 agent
    放进同一张表（切换是一次赋值）、`models.yaml` 只由 `prepare` 写；没采纳：缓存可用性（会过期，切换时本来就重查）。Codex 六条：lite-aicli
    自己的配置失败时所有 CLI 都不可用；手改选 Gemini 不能绕过警告；GET 与 PUT 共用锁；补了"运行中的调用切换后仍用原模型"和三种 CLI
    的启动测试；钉 lite-aicli 0.3.0（本阶段最后一步）
- [x] **Gemini 改走 Antigravity CLI**（2026-12-02，lite-aicli 0.3.1，Banyan client 0.2.2）：用 owner 的账号真实测试时，Google 已拒绝个人账号
  通过 Gemini CLI 调用（2026-06-18 起："This client is no longer supported for Gemini Code Assist for individuals"），后继是
  Antigravity CLI（`agy`）。Antigravity 条款 §6 明确禁止把它当"raw model proxy / inference backend"给别的软件用，违规可停 Antigravity
  使用权（不影响 Google 账号）；owner 知情后仍决定做，driver 名仍是 `gemini`（设置页、`llm.json`、API 都不变）
  - `models.yaml` 模板：Gemini `gemini-4-hydrogen-high`/`gemini-4-hydrogen-low`（免费档只有 Hydrogen）；已安装的数据文件夹里，**只把 0.2.x
    原样发出的那一行**换掉（`home.RETIRED_LINES`），学习者改过的行不动
  - 警告改成 Antigravity 的条款；`llm.json` 记下接受的是哪一版警告（`gemini_warning: antigravity-terms`），0.2.x 接受的旧警告不算数，
    选 Gemini 要再确认一次；lite-aicli 的风险声明升到第 3 版，启动时会再问一次
  - 验收：lite-aicli 真实跑 agy（`gemini-4-hydrogen-low`）：普通回答、工具调用、JSON schema、流式各 6–10 s；让模型跑 `ls /` 被拒且整次
    回复作废（不是每个工具都能被禁：`search_web` 照跑，所以第一个工具步骤就停掉整次运行）；doctor 用与运行相同的私有 home 检查登录
  - Banyan 真实验收（源码启动，owner 的免费档）：设置页切到 Gemini 先 409 警告、接受后 `llm.json` 记下警告 id；大纲 19 s、讲解 44 s、提问 164 s
    （source `llm`），强/弱模型各在其位。**但 11 次角色调用里 3 次撞 60 s 的 `role_timeout`**（重试都成功；后台任务自动重试），Codex 稳定在
    5–25 s——像是免费档的限速，原因从这边测不出来。已定（owner 2026-12-03）：Gemini 的所有超时 ×3——角色调用 180 s、回答循环 540 s；超时倍数跟模型一起切换（`RoleModel.timeout_scale`）

### 2026-12-03 — 大纲跨层拖拽与层数配置

owner 2026-12-03 的决定：层数上限是全局的 `BANYAN_OUTLINE_MAX_LEVELS`（3 或 4，默认 3）；升级只带走自己的子树；确认后也能跨层移动；
生成仍最多 3 层；调低上限不动已有数据。改了 §4（`depth` 范围，迁移 0011）、§5.1、§11.2。

- [x] `BANYAN_OUTLINE_MAX_LEVELS`；迁移 0011（batch，两种方言）把 `node_depth` 约束放宽到 0..3；`add_node` / `move_node` / 快速提问新增节点按配置检查，只拒绝让节点变深而超限的移动
- [x] `GET /topics/{id}` 带 `max_levels`；导出第 4 层用 `<h5>`、编号 `1.1.1.1`
- [x] 前端：编辑模式扁平可排序列表，横向拖动改层级（`projectDrop`）；菜单“升级 / 降级”；`Alt+Shift+方向键`；乐观更新（`applyMove`）
- [x] 验收（rebase 到 client 版之后）：后端 PostgreSQL 667、SQLite 667 通过（ruff、mypy、import-linter 全绿），前端 153 通过（typecheck、lint、build），e2e 12 通过（三个视口；新增"编辑大纲时把节点降一级"，桌面拖动、触屏用菜单）；迁移 0011 在 PG 测试 schema 上升级、降级、再升级通过，SQLite 由降到 baseline 再升回的测试覆盖；`BANYAN_OUTLINE_MAX_LEVELS=4` 下三个视口建出 4 层大纲并截图（编号 `1.3.1.1`，到上限后"降级"不可用）。
- **收尾记录**：/simplify（四个角度）改了：乐观更新从组件状态挪进 TanStack 的主题缓存（前端规则 1）；拖动只在悬停行或横向层数变化时重渲染，去掉多余的 `onDragOver`；用导出的 `descendants` 替掉组件里的 `isBelow`，`siblingsOf` 与 `childrenOf` 合一；升级 / 降级目标只在编辑模式计算；`maxLevels` 改为必填（`TopicLayout` 也传）；后端深度检查收成一个 `_check_depth`，去掉重复的 `GENERATED_DEPTH`（生成的层数只由 schema 限制，`replace_outline` 只防数据库上限）；测试不再按标题回查 id。未改：`projectDrop` 每次重建阅读顺序、`buildTree` 不做 memo（大纲只有几十个节点）。
  Codex review 四项：P2 一次移动失败时回滚到快照会抹掉之后还在途的移动——已修（先红后绿）：失败不回滚快照，由刷新带回服务器的大纲。驳回三项：P1"向下拖会落在目标行之后"——与 dnd-kit `arrayMove` 和排序动画显示的位置一致，不是错位；P1"深度数据可能不一致 / 跨主题移动"——跨主题父节点已返回 422，所有写入路径都维护 `depth`，`move_node` 改动前就信任它，Codex 未给出可复现场景；P2"缺组件级拖拽测试"——jsdom 没有布局，dnd-kit 的碰撞检测无法在组件测试中运行，真实拖拽由 Playwright 覆盖，落点规则由 `projectDrop` 单测覆盖。修复很小且不涉及 §4、§6、§8，没有再跑一次 Codex。
  实现中发现并修的：拖动开始事件没有 `delta`，与拖动中共用处理函数会在开始时抛错（TypeScript 因方法参数双变没报）；第 4 层的编号 `1.3.1.1` 挤到进度点，编号列改为可伸展。

### 2026-12-03 — Project

owner 2026-12-03 要求在主题之上加 project，并评估多个主题能否共享 memory 与 KB。评估：memory 本来只按用户存，所有主题已共享；KB 的检索已有"全部主题"一圈，
也已共享。owner 没有说明 project 主要解决什么，以下范围是代理的选择（owner 批准了计划）：只做分组 + 检索加"本 project"一圈；不做 project 之间的隔离
（会让现在能命中的跨主题知识查不到，见 §13 第 11 条）；memory 不分 project；删除 project 时主题保留；project 只有标题。改了 §4、§6.2、§8.2、§9、§11.2。

- [x] `projects` 表、`topics.project_id`（迁移 0012，batch，两种方言；外键具名，SQLite 上由 create_all 建的库也能降级）
- [x] `/projects` 增删改查；`/topics` 创建、修改、列表带 `project_id`；不存在的 project 422
- [x] 检索：节点 → 主题 → 本 project → 全部，与上一圈相同的范围不再查；`kb_search` 仍查全部主题
- [x] 前端：主题列表按 project 分组、新建 / 重命名 / 删除 project、在 project 中新建主题、主题设置里改 project
- [x] 验收：后端 PostgreSQL 684、SQLite 684 通过（ruff、mypy、import-linter 全绿），前端 160 通过（typecheck、lint、build），e2e 15 通过（三个视口，新增"新建 project → 在其中新建主题 → 列表分组"）；迁移 0012 在 PG 测试 schema 上降到 0011 再升回通过，SQLite 由降到 baseline 再升回的测试覆盖。
- **收尾记录**：/simplify（四个角度）改了：删除 project 不再手动清空主题的 `project_id`（SQLite 连接已开 `foreign_keys`，`ON DELETE SET NULL` 两种方言都生效）；`ProjectOut` 去掉没人读的主题数（服务端少一次 join 和改名时的一次计数，前端按 `/topics` 的 `project_id` 计数，只有一个来源）；`ProjectCreate` / `ProjectPatch` 合成 `ProjectIn`；主题列表一次 `useMemo` 分组，不在每次渲染里按 project 反复过滤；project 菜单抽成组件；`ProjectSelect` 自带可选标签，去掉重复的"没有 project 就不显示"判断。未改：最外圈"全部主题"仍包含本 project 的 collection（只查本 project 以外会少一份重复，但会改变各圈的语义；各圈并发，不增加延迟）。
  Codex review 一项：P2"`GET /projects` 没有 §9 写的主题数"——驳回实现、改文档：这个数是 simplify 有意去掉的（前端从未读取），§9 原文是实现前写的，已改为与实现一致。没有其他发现。
  **事故（2026-12-03，修复后补记）**：0012 在 owner 的客户端库上升级时删掉了全部节点、支线、消息和笔记。SQLite 的 batch 会复制表再 DROP 旧表，而 Banyan 的 SQLite 连接开着 `foreign_keys`，DROP `topics` 触发 `ON DELETE CASCADE`（0011 对 `nodes` 也一样：从旧版本升级会删掉支线和消息）。测试没发现，因为升级测试用的是空库。修复：`migrations/env.py` 在 SQLite 上迁移前关外键、迁移后跑 `PRAGMA foreign_key_check`；`test_sqlite_revisions_keep_the_learners_rows` 带数据降到 baseline 再升回，修复前红、修复后绿。owner 的数据从 SQLite 空闲页恢复了一部分（differentiation 39 个节点、1 篇讲解、1 份笔记；postgresql rls 的大纲没能找回，主题退回草稿，讲解在本地知识库文件夹里还在），原库备份在 `~/Library/Application Support/Banyan-rescue-2026-12-03/`。
  另：`test_jobs.py::test_many_workers_never_claim_the_same_job`（20 个并发 claim）在 PG 上偶发失败（第一次全量运行与一次单独重跑各失败一次），之后的单独运行与全量运行都通过；本次改动不碰任务表，原因未查，留作已知不稳定测试。

### 2026-12-05 — 导入文档

owner 2026-12-05：把一份 HTML / Markdown（例如 claude.ai artifact 另存的 HTML）导入成主题，按 h2 / h3 建树，在节点上继续学习、提问。原文作讲解（方案 A）、后端解析（方案 1）、导入原文与模型讲解同等信任（A）都是 owner 选的。设计：`docs/superpowers/specs/2026-12-05-doc-import-design.md`；计划：`docs/superpowers/plans/2026-12-05-doc-import.md`。改了 §4、§5.6、§9、§11.2 与 `AGENTS.md` 规则 5。

- [x] `messages.source` 加 `imported`（迁移 0013，batch，两种方言；有 imported 消息时降级先报错，不改写来源）
- [x] `banyan/importing/`：Markdown 与 HTML 解析成树（h1 规则、跳级、超限并入正文、去节号、双语只留一种、清洗、Mermaid 代码块、图片占位、GFM 表格）
- [x] `services/doc_import.py` 与 `/imports/document/preview`、`/imports/document`；导入讲解不接受反馈；笔记里 `kind=imported`
- [x] 前端导入对话框、来源徽章、导入讲解无反馈按钮
- [ ] 验收：两种方言全套、前端全套、e2e 三个视口；导入真实的《llm-steward 学习手册》并截图

收尾（2026-12-05）：PostgreSQL 与 SQLite 各 760 通过；ruff、mypy、import-linter（8 条契约）绿；前端 174 通过、typecheck、lint、build 通过；e2e 18 通过（三个视口，含导入）。**未完成**：真实手册的导入与截图——需要 owner 把 artifact 另存为 HTML（测试用的是从手册裁下的样本）。
- simplify：解析放进线程（`asyncio.to_thread`，最大 5 MB 不卡事件循环）；建树改为预先分配 uuid7、按表各 flush 一次（原来每节点两次）；语言检测合成一个 `detect_language`，HTML 不再测两遍；`_flank` 只读相邻文本的首尾字符；预览去掉可推导的 `depth`、`has_body`（顺带修了第三层缩进两次）；对话框的语言由请求推导。**顺带发现的缺陷**：导入的小节被算作"回答"，用量页和学习指南页脚都多算——加 `ANSWER_SOURCES`（`models/enums.py`），先写失败测试再修。未采纳：在渲染器层修 CJK 粗体规则（两个渲染器都要加依赖，留作后续）；和 `OutlineDraft` 抽公共单选组件（超出本次改动）；文件名改从 provenance 取（设计要求徽章写文件名，`path` 里已有）。
- Codex：一条 P2，确认——Markdown 里的图片原样存下，打开节点时浏览器会去请求外链（与设计"图片不导入、留占位"不符）。修复：代码块与行内代码之外的 `![alt](…)`、`![alt][ref]` 换成 `[image: alt]` / `[图片：alt]` 并计入警告，先红后绿。它顺带提到的 Markdown 里的原始 `<img>`：前端 react-markdown 不开 rehype-raw、导出用 `html=False`，原始 HTML 不渲染，不另处理。
- 提交后的安全审查（2026-12-05），四条：(1) HTML 正文里字面写着的 `![x](url)` 会被当成图片——HTML 也过一遍 `replace_images`；(2) 正则认图片和 CommonMark 不完全一致（如 `![a [b]](url)`）——根上的修法放在前端渲染器：`img` 一律显示成 `[alt]`、不加载（学习指南本来就不放图片），对模型回答也一样；(3) 行内代码的正则在一行里回溯，1.3 MB 用了 69 秒——改成按反引号串长度建索引的线性扫描；(4) 导入正文不包标签进提示词：这是 owner 选的信任级别 A，按设计不改。前三条先红后绿。

### I1–I3 — 导入 Claude / ChatGPT 历史对话（2026-12-04）

owner 2026-12-03 / 04：把 Claude.ai 与 ChatGPT 里平铺的旧对话按树组织起来，同时提取知识进 KB（§15）。设计：`docs/superpowers/specs/2026-12-03-chat-import-design.md`；
计划：`docs/superpowers/plans/2026-12-04-import-i0-i1.md`。在分支 `feat/chat-import` 上做。

**I1 解析与去重**
- [x] `banyan/importing/chats/`：Claude 与 ChatGPT 两种导出（ChatGPT 从 `current_node` 回到根；跳过 system / tool / 隐藏消息；附件与图片留占位），只读 zip 里的 `conversations*.json`，解压后大小限制，坏对话列为无法解析
- [x] `import_conversations`、`import_runs`（迁移 0014，两种方言；同时一个未结束的 run 由唯一索引保证）
- [x] `/imports/chats` 上传、查看、缩小选择、取消；按水位分新增 / 有新轮次 / 有改动 / 未变；token 估算
- [x] CLI `banyan import-chats <file>`
- [x] 前端导入页（上传与选择），菜单入口由 `chat_import_enabled` 控制
- [x] 验收：两份合成导出（含 ChatGPT 分叉树、Claude 附件）解析正确；同一文件上传两次第二次全部未变；追加轮次只多出新轮次；zip bomb 与缺字段的对话被拒或列为无法解析；两种方言全套、前端全套、e2e 三个视口
- [ ] 验收：owner 的真实导出跑一次解析（只看统计，不提交数据）——等 owner 提供导出文件

I1 收尾（2026-12-05）：后端 PG / SQLite 各 815 通过，ruff / format / mypy / lint-imports（8 条契约）干净，PG 迁移 0013↔head 往返且 `alembic check` 无漂移；前端 typecheck、lint（0 错误）、183 个测试、build；e2e 21 个通过（三个视口）。
- simplify（四路审查）：`active` 只由 `status` 推出（`FINISHED_IMPORT` 成为唯一来源，接口多了 `finished`）；上传时把每段对话的分类存进 `import_runs.items`，查看和缩小选择不再读 `turns`；重新上传时内容哈希没变就不重写 `turns`；解析逐个文件进行，上传按约 4 MB 批量落盘；CLI 合并错误处理；前端错误文案并入 `failure.*`、用 `Input` 组件、`IMPORT_STATES` 放进 `lib/enums`、两个上传 helper 合成 `requestUpload`、`Row` 用 memo；遇到 409 刷新列表直接打开那个未结束的 run（不再用正则解析错误文本）。没采纳：按文件名选 Content-Type（OpenAPI 契约写的就是 zip/json，成本很小）；列表接口瘦身（I1 列表很短）；常量表达式上的部分唯一索引（两种方言和 `alembic check` 有风险，改用推导加 CHECK 约束）。
- Codex：(1) High，绕过 ORM 可以写入 `status=parsed, active=NULL`，唯一索引就漏掉了它 → 加 CHECK `ck_import_runs_active_matches_status`，先写原始 SQL 测试看到失败再修；(2) Claude 导出里形状不对的字段（如 `attachments: 7`）让整个文件失败 → 只把这段对话列为无法解析，先红后绿；(3) zip 只认 `conversations(-数字).json` → 按文件名认 `conversations*.json`，与清单一致，先红后绿；(4) 409 测试没证明打开的是那个 run → run-9 给了不同的统计，断言它的摘要。其中"URL 必须带上 run id"一点没采纳：页面会直接打开列表里未结束的那个 run，地址栏带不带 id 不改变行为。

**I2 切段、归组、审阅、建树**
- [x] 两个 role 与 prompts、`import_segment` / `import_group` / `import_apply` 任务、估算与预算、审阅页、apply（2026-12-05，计划 `docs/superpowers/plans/2026-12-05-import-i2.md`）
- [ ] 验收（FakeLLM 部分全部通过，2026-12-05；只差 `-m llm`，等 owner 的一小份真实导出）：切段覆盖校验与失败降级；归组的编号映射与未知编号；第二批看得到第一批的草稿；预算耗尽停住、追加后继续；apply 一个事务建出主题 / 节点 / 支线 / 消息且 provenance、`source=imported` 正确；重复 apply 不重复建；放置到已删节点回到未归类；e2e 上传 → 审阅 → 建树 → 大纲里看到支线（三个视口）；`-m llm` 用 owner 的一小份真实导出看分组是否合理

收尾记录（I2，2026-12-05）：
- 整支线评审（全新上下文）找到 6 个 Important，全部先写失败测试再修：(1) 最后一个切段 / 归组任务运行时暂停，恢复后 run 永远卡住 → 暂停中的 run 也交给归组，归组任务在暂停时等待而不是结束；(2) `import_group` / `import_apply` 任务 dead 后 run 卡在 grouping / applying → 归组 dead 时未放置的段进未归类、run 进 review，apply dead 时回 review 并在审阅页说明（`apply_failed`）；(3) 重试的对话还在切段时可以建树，那段对话的轮次会被跳过却推进水位 → 审阅列出“正在重新切段”、轮询、建树 409，同一对话不能重复重试，run 离开审阅后到达的段不再写入；(4) 建树因目标被删退回审阅时前端还显示旧数据 → run 状态变化时重新取审阅；(5) 导入支线里的追问不经关闭 / 标好就进笔记 → 只有导入的轮次立即算素材，追问按提问支线的规则；(6) 估算不含归组，按估算设预算会在归组时停住 → 估算加上按批估的归组（每段对话按 3 段、每批读一份大纲额度），I1 的估算测试随之更新。
- simplify：审阅的两个写接口不再重建整个审阅；生成 run 的 `waiting_jobs` / `Admission` 复用；卡片计数用 GROUP BY；对话列表与 `import_origin` 不读 `turns`；归组按批取段（LIMIT）；`estimate_tokens` 一处；apply 批量写卡片；`import_origin` 放到 `BranchDetail`；前端复用 `ProjectSelect`、统一的结算 hook（只刷新列表）、forest 只按数据重算。没做：两种 run 共用一个预算状态机（跨 `runs.py` 的大重构）；`placement` 改成真实列、去掉 `branches.import_segment_id` 与 `import_segments.branch_id` 的双向引用（改 §4 数据模型）；徽章从 path 读 provider（AGENTS 规则 5 以 provenance 为准）。
- Codex：一条 High。长对话分几块读时只按一次输出额度准入 → 按块数给输出额度，先红后绿。没采纳的部分：并发切段任务各自准入可能略超预算——与生成 run（§5.1.1）同一机制，超出上限约为并发数 × 一次估算，spec §5.4 要求复用这套机制。
- 留下的小问题（记入计划账本）：缺时间戳的导入轮次排序；取消时正在运行的归组仍写草稿；API 直接移动带子节点的提议节点不复查子树；0015 的外键未命名；审阅中的重试不受预算约束；清空节点的提议主题仍会建出空主题；审阅中不能取消；归组 prompt 里提议标题未包裹。

**I3 知识卡片**
- [ ] 卡片审核页、批量决定、`kb_propose` 路径与 tags、删除主题时的条目处理
- [ ] 验收（FakeSteward）：未审核卡片不产生任何 steward 写入；批量接受 N 张入队 N 个任务且键稳定；被 steward 判 high 的卡片显示审核中；`-m steward_live` 接受一张卡片后可被检索到

### 之后（v2 候选）

- Claude Agent SDK 模式（`answer.compose` 的可选后端）
- Markdown / Obsidian 导出
- 迁移 Oracle Cloud Always Free（API key 模式）

## 13. 待定问题

不要静默决定；询问，或在配置后面实现保守选项。

1. ~~默认搜索 provider~~ **已解决（2026-11-12）**：Tavily（owner 决定）；Protocol + 一个 adapter，由配置选择（§7.3）。
2. ~~steward 审核策略~~ **已解决（2026-11-11）**：`CollectionCreate.review_policy` 支持 `low/medium → auto`，见 §8.1。遗留：steward 自己定级为 high 的内容进审核队列，Banyan 不绕过。
3. ~~embedding 一致性~~ **已解决（2026-11-12）**：steward 默认记忆引擎改为 lite-mem，向量用 bge-m3，与 lite-rag 一致（mem0 的 MiniLM 只在切回 mem0 时出现）。
4. **删除节点**时的 KB 条目：**v1 采用保守选项**（不自动失效，UI 提示用户选择，§4），用户可改。
5. **KB 直出**时是否完全不调用模型（直接展示检索到的历史答案）以进一步省 token？**v1 采用保守选项**（`answer.from_kb` 便宜模型改写）；若要切换，加 `BANYAN_KB_VERBATIM=true`，`path` 中记 `answer: verbatim`，provenance 为空。
6. ~~Claude Agent SDK 模式~~ **已解决（2026-11-13，owner 同意）**：不单独做。Claude 订阅经 llm-gateway v2.1（`/v1/chat/completions` 支持客户端工具）
   走现有 role 层：roles 文件里 provider `openai_compatible` 指向网关、模型 `claude-sub`；工具仍是 Banyan 自己的 `kb_search` / `web_search` /
   `web_fetch`，入库路径不变。`-m llm` 与结构化 role 已经实测通过（§12 B4）。只适用于宿主机上的 `banyan serve`（网关只听 loopback）。
   **补充（2026-11-30，A4）**：部署在 VM 上时，订阅也可以来自 owner 自己的电脑——provider `aicli`（§7.1）经 Banyan 里挂的 lite-aicli hub 与
   笔记本上的 `liteaicli connect`，同样是 `openai_compatible`，工具与入库路径不变；VM 上只有 `notes.update`、`node.explain` 这样配置，
   connector 离线时交互请求报 `connector_offline`，后台任务暂停到它回来。
7. ~~License~~ **已解决（2026-11-13，owner 同意）**：Apache-2.0，与 lite-rag、llm-steward、lite-mem 一致；仓库根目录 `LICENSE`，`backend/pyproject.toml` 已声明。
8. **记忆是否先确认再生效**（§8.5）：steward 默认自动写入。v1 接受自动写入 + 可删除 + 可置顶（B5 实现记忆页）。若要"确认后生效"，需向 steward 提 namespace 级 `memory_policy: confirm` 的变更需求。**已决定（2026-11-13，owner）**：接受 v1 的降级（自动写入 + 记忆页可删除、可置顶），不向 steward 提 `memory_policy: confirm`。
9. **判定阈值校准**：`judge.sufficiency` 的 `coverage` 由便宜模型自报，未校准。B3 验收后用真实问答样本抽查命中答案的反馈率，若 `wrong` 率明显高于路径 2，上调阈值或改用两段判定。
10. **讲解生成方式的默认值**：v1 默认 `prefetch`（2026-11-11 建议，用户可在新主题流程中改选，也可改配置 `BANYAN_DEFAULT_EXPLAIN_MODE`）。
11. **project 之间是否隔离 KB 与 memory**（2026-12-03）：现在不隔离——本 project 只是检索时更近的一圈，"全部主题"一圈和 memory 仍跨 project。隔离（例如工作与个人学习分开）
    需要：检索的最外圈改成本 project、`kb_search` 只查本 project、memory 按 project 分 user 或 namespace（steward 的记忆按 `user_id` 精确匹配，§8.2），
    并决定未分组主题的范围。等 owner 决定。

### 向 steward 提出的变更需求（不在 Banyan 侧绕过）

| 需求 | 用途 | 临时方案 |
|---|---|---|
| `EntryCreate` 接受 `valid_to`（`EntryOut` 与检索的有效期窗口已有，2026-11-12 核对）与 `source_refs` | web 来源条目的有效期与结构化来源 | tags 编码 + Banyan 按 `messages.valid_to` 过滤过期条目（§8.2） |
| `EpisodeCreate.context` 或 metadata | 学习状态信号 | 附加 system 消息 |
| namespace 级 `memory_policy: confirm` | 记忆先确认再生效 | 自动生效 + 可删除（§8.5） |
| 按 entry 的反馈端点 | 不经 retrieval 的条目评价 | 只对本次检索的 item 反馈（§6.3） |
| SDK 写入方法接受调用方的 `idempotency_key` | 用 SDK 客户端发请求，同时保留按来源派生的键 | httpx 直接调 REST，只用 SDK 的模型（§8.3） |
| `EntryCreate.author_type`（`ai`） | 模型生成的条目如实记录作者，steward 的审核与统计能区分 | tag `author:ai`（§8.1、§8.2） |

## 14. 两种形态：Server 版与 Client 版（2026-12-01）

完整设计：`docs/superpowers/specs/2026-12-01-client-edition-design.md`（owner 2026-12-01 审批）。要点：

- **Server 版**不变：PostgreSQL + llm-steward + 部署在 VM / 本机（§12 B6、A4）。
- **Client 版**：下载对应平台的 zip（PyInstaller onedir，不需要 Python / uv / Docker / Postgres / Ollama），解压运行，浏览器打开
  `localhost`。数据库用 SQLite；知识库是本地 Markdown（每条一个 `.md`，SQLite FTS5 trigram 索引），实现同一个 `StewardClient`
  Protocol，pipeline 不变；模型只经本机登录的 CLI（Claude Code、Codex，Gemini 经 Antigravity CLI `agy`——Google 已停止个人账号用
  Gemini CLI，§12 2026-12-02）走 lite-aicli 的本地入口，不用 API key；Gemini 默认 `gemini-4-hydrogen-high`/`-low`，选它前警告
  Antigravity 条款禁止这种用法、可能停用其使用权；
  DeepSeek 暂不做；macOS、Windows、Linux 三平台。记忆只做手动与置顶。两种形态不混搭。
- 规则 1 已改写（C2）：知识只经 `StewardClient` Protocol——server 版是 steward，client 版是本地 Markdown（§8 开头）。

## 15. 导入 Claude / ChatGPT 历史对话（2026-12-04）

owner 在 Claude.ai 和 ChatGPT 里有大量历史对话，两边侧边栏都是按时间排的平铺列表。导入把它们**按树组织起来**：同一主题的对话归进同一棵树，
对话按话题切段，每段作为一条 `imported` 支线挂在最相关的节点下；同时从对话里提取知识卡片，owner 审核后进 KB（owner 2026-12-03 选 A + C）。
完整设计（流程、表、roles、任务、API、风险、决策记录）：`docs/superpowers/specs/2026-12-03-chat-import-design.md`；阶段与验收见 §12 I1–I3。

与 §5.6“导入文档”是两个功能：导入文档把一份 HTML / Markdown 建成一个主题，不调模型；导入历史对话处理整个账号的导出，调模型切段与归组。
两者共用 `messages.source=imported`（迁移 0013）与 `SourceKind` 的 `imported`；代码与配置分开命名：解析器 `banyan/importing/chats/`，
服务 `services/chat_imports.py`，接口 `/imports/chats*`，配置 `BANYAN_CHAT_IMPORT_*`（2026-12-05 实现时为避开导入文档已用的名字而定）。

- **导出是手动的**（owner）：两边没有面向个人账号的 API；owner 导出 zip 后上传（导入页，或 CLI `banyan import-chats <file>`），格式自动识别。
- **按话题切段**（owner），一段对话可以落在不同节点甚至不同主题，保留“来自同一原对话”的链接。
- **先审后建**：Banyan 给出分组建议（主题、大纲、每段挂在哪），owner 在审阅页调整、确认后才建树；新导入优先归入已有的树。
- **知识先审核再生效、按主题批量接受**（owner）：卡片暂存在 Banyan 的 `import_cards`（方案 A：steward 候选 7 天过期、没有批量接受、`review_policy` 按 collection），接受后走现有 `kb_propose`。
- **归组读摘要，不用向量**：强模型读每段的标题与一句摘要（规则 1 禁止 Banyan 写向量）；切段与提取卡片合并成一次便宜模型调用；增量导入与首批导入同一算法。
- **去重与水位**：`(provider, external_id)` 唯一；再次上传时没变的跳过，接着聊过的只处理水位之后的轮次，改过旧消息的提示“原对话有改动”。
- **先估算再花钱**：预算、暂停、取消与“全部生成”（§5.1.1）同一套；同时只有一个未结束的导入 run。
- **来源**：导入的 assistant 消息 `source=imported`、provenance `import:<provider>:<model|unknown>`、无引用；UI 徽章写“导入 · ChatGPT / Claude”。
- **两种方言**：新表与迁移在 PostgreSQL 与 SQLite 上都能升降；client 版 `import.group` 用强模型、`import.segment` 用弱模型。
- 非目标：自动拉取对话；把导入的轮次交给 steward 当 episode；图片与附件（只留占位）；Claude Projects / GPTs 的结构；导入后自动生成讲解（导入的主题 `explain_mode=manual`）。
