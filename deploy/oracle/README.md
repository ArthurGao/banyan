# 部署：Oracle VM + Neon + Vercel（owner 2026-11-13）

| 部分 | 放在哪 | 说明 |
|---|---|---|
| 前端 | Vercel（Hobby，项目根 `frontend/`） | 静态 SPA；`VITE_BANYAN_API_ORIGIN=https://api.<ip>.sslip.io`；`frontend/vercel.json` 把其余路径回落到 `index.html` |
| Banyan API + worker | Oracle VM `banyan`（A1 1 OCPU / 6 GB，Sydney，Ubuntu 24.04 aarch64） | systemd 用户单元 `banyan-api`，只听 `127.0.0.1:8800`；Caddy 在 443 用 Let's Encrypt（sslip.io）反代，SSE 不缓冲 |
| llm-steward | 同一台 VM，`banyan-steward`（lite-rag + lite-mem 进程内） | 只听 loopback `:8600`；向量用 VM 上的 Ollama `bge-m3:567m`；记忆抽取经 llm-gateway 的 `claude-sub-haiku` |
| llm-gateway | 同一台 VM，`llmgw`（llm-gateway 仓库的 `deploy/llmgw.service`） | 只听 loopback `:8787`，开 bearer token（`~/.config/llmgw/env`）；持有 owner 的 Claude 订阅登录 |
| 数据库 | Neon 项目 `banyan`（aws-ap-southeast-2） | 两个库 `banyan`、`llm_steward`，pgvector；**用 direct 连接串（不带 `-pooler`）**：asyncpg 的语句缓存、`search_path` 启动参数和 psycopg 的预编译都过不了事务模式的连接池 |

**Neon 免费版能休眠的前提**：两个 worker 都开空闲模式（`BANYAN_WORKER_IDLE_AFTER_S=120`、
`STEWARD_WORKER_IDLE_AFTER_S=120`）。最后一个请求或任务过去 2 分钟后它们不再查库，只在有请求、到期任务（重试、
挂起的 run 例外）或 steward 的缓冲区空闲刷新时醒来；Neon 再过 5 分钟挂起。不开的话 worker 每秒查一次，计算永不
休眠，每月约 183 CU-h，超过免费的 100 CU-h。浏览器开着的标签页每 30 s 查一次 `/health`，也会让库醒着——用完关掉标签页。

## 一次性准备（已做过的打勾）

1. [x] VM：`oci compute instance launch`（cloud-init：4 GB swap、iptables 放行 80/443、只允许密钥登录、linger）；
   SSH 别名 `banyan-vm`（`~/.ssh/banyan-vm`）。安全列表沿用 `cairn-demo-vcn`：22 只对 owner 的 IP。
2. [x] 软件：uv、Ollama（`ollama pull bge-m3:567m`）、Caddy（官方 apt 源）、Node 22 + Claude CLI。
3. [x] Caddy：`/etc/default/caddy` 写 `BANYAN_API_HOST=api.<ip 用 - 连>.sslip.io`，drop-in
   `/etc/systemd/system/caddy.service.d/banyan.conf` 加载它。
4. [x] llm-gateway：`deploy/oracle/ship.sh gateway`；配置 `deploy/oracle/llmgw.config.yaml` → `~/.config/llmgw/config.yaml`；
   token 在 VM 上生成到 `~/.config/llmgw/env`（mode 600）。
5. [ ] **owner 在 VM 上登录 Claude**：`ssh banyan-vm`，`claude auth login`（打印链接，在电脑上打开、登录、粘回代码）。
6. [ ] Neon：建项目与两个库/角色，`CREATE EXTENSION vector`（两个库各一次）；连接串只放 VM 的 env 文件。
7. [ ] VM 上的 env 文件（mode 600，模板在本目录）：`~/.config/banyan/banyan.env`、`~/.config/banyan/steward.env`、
   `~/.config/banyan/roles.yaml`。`GATEWAY_KEY`、`LITEMEM_LLM__API_KEY` 都等于 `LLMGW_TOKEN`。
8. [ ] steward：`uv run steward migrate`，`steward ns apply -f ~/banyan/deploy/steward/banyan.yaml`，建两把 key（`deploy/README.md` §2）。
9. [ ] 数据：本机 `banyan` 库与 `llm_steward` 库**一起**迁过去（`pg_dump -Fc` → `pg_restore --no-owner`），保持 Banyan 存的
   steward id 有效；或者两边都从空库开始。
10. [ ] Vercel：新项目（根目录 `frontend/`，`pnpm build`，输出 `dist`），环境变量 `VITE_BANYAN_API_ORIGIN`；把生产域名写进
    `BANYAN_CORS_ORIGINS`。

## 订阅经 liteaicli connect（A4，owner 2026-11-30）

`notes.update` 与 `node.explain` 不走 VM 上的 llm-gateway，而是走 owner 笔记本上的 Claude 订阅：Banyan 进程里挂着
lite-aicli 的 hub（`/aicli`，lite-aicli v0.2.0），笔记本上的 `liteaicli connect` 经 Caddy 拨进 `wss://<api host>/aicli/connect`；
这两个 role 调 hub 的 facade `http://127.0.0.1:8800/aicli/a/owner/v1`（只听本机，Caddy 对 `/aicli/a/*` 回 404）。其余 role 不变。

一次性配对：

1. VM 的 `banyan.env` 加 `BANYAN_AICLI_TOKENS_FILE`、`BANYAN_AICLI_ACCOUNT=owner`、`LITEAICLI_FACADE_KEY`（≥ 32 字符，模板见本目录）；
   `roles.yaml` 按 `roles.yaml.example` 加 provider `aicli`、模型 `claude-sonnet-5-5`，两个 role 指过去。重启 `banyan-api`。
2. 在 VM 上发 token（只显示一次，文件里只存 SHA-256）：
   ```bash
   ssh banyan-vm 'cd ~/banyan/backend && ~/.local/bin/uv run --frozen liteaicli hub token create --account owner --label laptop --file ~/.config/banyan/hub-tokens.json'
   ```
   撤销：`… liteaicli hub token list|revoke <id> --file …`（在线的 connector 一个 ping 内被断开）。
3. 笔记本：`uv tool install "lite-aicli[claude,connect] @ https://github.com/ArthurGao/lite-aicli/releases/download/v0.2.0/lite_aicli-0.2.0-py3-none-any.whl"`，
   按 lite-aicli README 完成 Claude Code 登录、`liteaicli accept-risk`、`liteaicli doctor`；token 存进 mode 600 的文件，
   `~/.config/liteaicli/config.toml` 顶部加 `hub = "wss://<api host>/aicli/connect"` 与 `token_file = "~/.config/liteaicli/token"`，
   `models` 里要有 `claude-sonnet-5-5`。然后 `liteaicli connect`，开着即可（它不开端口，掉线自动重连）。

离线时（笔记本关了或没跑 `liteaicli connect`）：

- 用户请求的讲解：SSE `error {code: connector_offline}`，前端显示"你的电脑离线：在电脑上启动 liteaicli connect 后重试"和"重试"；
  快速提问的归类（若也配到 `aicli`）是 502 `connector_offline`。订阅当日额度用完是 `aicli_over_limit`。
- 后台任务（笔记更新、预读与全部生成的讲解）**无限期暂停**：不消耗重试次数、不受 24 小时窗口限制，不留失败的讲解，
  6 小时才兜底再试一次（Neon 照样休眠）；connector 一连上（Banyan 每 5 s 在内存里看一次），暂停的任务立即到期、worker 被唤醒。
  额度用完的任务等到服务器本地午夜（最多 6 小时）。
- `/health` 的 `checks.aicli`：`ok`（connector 在线）/ `unreachable` / `not_configured`，只作提示，不影响总状态，所以
  `ship.sh` 的冒烟与顶栏徽标不会因笔记本关机而失败。
- hub 的连接在本进程内存里：`banyan-api` 只能跑一个副本（现在就是一个）。hub 也在这个进程里恢复暂停的任务，所以 worker
  必须跑在 `banyan serve` 里（默认，VM 就是这样）：配置了 hub 时 `BANYAN_RUN_WORKER=false` 启动失败，`banyan worker` 拒绝启动。

## 发布

```bash
deploy/oracle/ship.sh            # banyan + steward + gateway：只发已提交的代码，uv sync，装单元，重启，冒烟
deploy/oracle/ship.sh banyan     # 只发 Banyan（冒烟：经 Caddy 的 /health 各项 ok）
ssh banyan-vm journalctl --user -u banyan-api -f
```

## 安全

- 公网只有 22（owner 的 IP）、80/443（Caddy）。8600、8787、11434 只听 loopback。
- lite-aicli hub：公网只有 `/aicli/connect`（要配对 token）；facade `/aicli/a/*` 在 Caddy 回 404，且 facade 自己只认 loopback
  对端、拒绝带 `X-Forwarded-*` / `Forwarded` / `Via` 的请求，还要 `LITEAICLI_FACADE_KEY`。token 泄露时在 VM 上 `revoke`。
- API 要 `BANYAN_API_TOKEN`；CORS 只放行 Vercel 的生产域名。
- VM 持有 owner 的 Claude 订阅登录：只有 owner 触发调用，不给任何人 SSH 或 token；怀疑泄露时到 claude.ai 注销该会话并换
  `LLMGW_TOKEN`（KB `global/accounts/oracle-vm`）。
