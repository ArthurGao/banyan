# Banyan on your computer (client edition)

[English](#english) · [中文](#中文)

## English

Banyan runs on your own computer and answers through an AI subscription you are signed in to:
Claude, ChatGPT or Gemini. Nothing else to install: no Python, Docker or database.

### 1. Install and sign in to at least one AI tool

Banyan uses the vendor's own command-line tool with your own subscription. Install one (or more) and
sign in once in a terminal; Banyan never sees your credentials.

| AI | Tool | Sign in |
|---|---|---|
| Claude (Pro or Max) | Claude Code: <https://claude.com/claude-code> (on Windows use its native installer) | run `claude`, type `/login` |
| ChatGPT (Plus, Pro, …) | Codex: `npm install -g @openai/codex` | `codex login`, choose ChatGPT |
| Gemini | Antigravity CLI: `curl -fsSL https://antigravity.google/cli/install.sh \| bash` (Google retired Gemini CLI for personal accounts) | run `agy`, sign in with Google |

> Your subscription, your risk: the vendors' terms restrict products that run on consumer
> subscriptions, and heavy use may be rate-limited. Banyan shows this notice once and asks you to
> accept it. **Gemini: Antigravity's terms forbid using it as a model backend for other software, which
> is what Banyan does; Google may suspend your Antigravity access for it.** Banyan asks again before you choose Gemini.

### 2. Download and unzip

From the [latest release](https://github.com/ArthurGao/banyan/releases/latest), take the zip for your computer:

| Computer | File |
|---|---|
| Mac with Apple silicon (M1 and later; Intel Macs are not supported) | `banyan-<version>-macos-arm64.zip` |
| Windows | `banyan-<version>-windows-x64.zip` |
| Linux (glibc 2.35 or newer: Ubuntu 22.04+, Debian 12+) | `banyan-<version>-linux-x64.zip` |

Check it against `SHA256SUMS` if you like, then unzip it anywhere. You get a folder `banyan`.

### 3. Start

Open the `banyan` folder and double-click `banyan` on macOS; on Linux run `./banyan/banyan` in a
terminal (a file manager usually starts it without one, and the first start needs one to ask you).
The builds are not signed yet, so the first time:

- **macOS**: run `xattr -dr com.apple.quarantine banyan` in the folder that holds it (this clears every
  file at once; *System Settings → Privacy & Security → Open Anyway* would ask again for each library).
- **Windows**: double-click `banyan.exe`. SmartScreen warns about an unsigned program: choose
  *More info → Run anyway*.

The first start shows the notice (type `y`), checks that Claude Code is signed in, and opens your
browser, already signed in. Keep the terminal window open while you study; press Ctrl-C there to stop.
Starting again while Banyan runs only opens the browser.

### 4. Choose the AI

Open the menu (⋯) › **AI**. Each AI shows whether it is ready (installed and signed in) and its two
models: one writes outlines, explanations and answers, the other judges and takes notes. Pick one;
the next request uses it. One that is not ready says why and cannot be picked. Banyan starts with
Claude, and still starts when the chosen AI is signed out, so you can switch here.

### 5. Your data

Everything is in one folder: `~/Library/Application Support/Banyan` (macOS), `%APPDATA%\Banyan`
(Windows) or `~/.local/share/banyan` (Linux).

- `knowledge/` — what Banyan learned, as Markdown files you can read and edit (one folder per topic).
- `banyan.db` — topics, outlines, answers and notes.
- `banyan.env` — settings, including the token that signs the browser in; keep it private.
- `models.yaml` — each AI's two models; edit it to change models, then restart Banyan.
- `llm.json` — which AI you chose on the AI page.

Back up the folder to keep your study. Set `BANYAN_HOME` to keep it somewhere else.

### 6. Upgrading

Your data stays where it is: the zip holds only the program.

1. Stop Banyan (Ctrl-C in its terminal window).
2. Download the new zip from the [latest release](https://github.com/ArthurGao/banyan/releases/latest)
   and unzip it. Replace the old `banyan` folder with the new one (or delete the old one).
3. Start the new one as in step 3, including the first-time step for macOS or Windows.

The first start of a new version brings `banyan.db` up to date by itself; topics, notes and the
knowledge folder carry over. Your `banyan.env`, `models.yaml` and `llm.json` are kept. Do not go back to an
older version afterwards: it cannot read a database a newer one has updated. Back up the data folder
first if you want a way back.

## 中文

Banyan 在你自己的电脑上运行，回答走你已登录的 AI 订阅：Claude、ChatGPT 或 Gemini。不需要另外安装 Python、Docker 或数据库。

### 1. 安装并登录至少一个 AI 工具

Banyan 通过厂商官方的命令行工具使用你自己的订阅。装一个（或几个），在终端里登录一次；Banyan 不会接触你的登录凭据。

| AI | 工具 | 登录 |
|---|---|---|
| Claude（Pro 或 Max） | Claude Code：<https://claude.com/claude-code>（Windows 用它的原生安装包） | 运行 `claude`，输入 `/login` |
| ChatGPT（Plus、Pro 等） | Codex：`npm install -g @openai/codex` | `codex login`，选 ChatGPT |
| Gemini | Antigravity CLI：`curl -fsSL https://antigravity.google/cli/install.sh \| bash`（Google 已停止个人账号使用 Gemini CLI） | 运行 `agy`，用 Google 登录 |

> 订阅是你的，风险也是你的：厂商条款限制在个人订阅上运行的产品，用得多可能被限流。Banyan 第一次启动时会显示这段说明，
> 由你确认。**Gemini：Antigravity 的条款禁止把它当作其他软件的模型后端，Banyan 正是这样用的；Google 可能因此停用你的 Antigravity。**选 Gemini 前 Banyan 会再问一次。

### 2. 下载并解压

在[最新 Release](https://github.com/ArthurGao/banyan/releases/latest) 页面下载适合你电脑的 zip（见上表：Apple 芯片的 Mac 用 `macos-arm64`（不支持 Intel 的 Mac），Windows 用
`windows-x64`，Linux 用 `linux-x64`，需要 glibc 2.35 以上，即 Ubuntu 22.04+、Debian 12+），可以用 `SHA256SUMS` 校验，然后解压到任意位置，得到一个 `banyan` 文件夹。

### 3. 启动

macOS 上打开 `banyan` 文件夹双击 `banyan`；Linux 上请在终端运行 `./banyan/banyan`（文件管理器通常不带终端启动，而第一次启动
需要在终端里确认）。目前没有签名，第一次：

- **macOS**：在它所在的目录运行 `xattr -dr com.apple.quarantine banyan`（一次放行所有文件；"系统设置 → 隐私与安全性 → 仍要打开"
  会对每个库再问一遍）。
- **Windows**：双击 `banyan.exe`。SmartScreen 会提示未签名的程序：点"更多信息 → 仍要运行"。

第一次启动会显示风险说明（输入 `y`），检查 Claude Code 是否已登录，然后自动打开浏览器并已登录。学习时保持终端窗口开着，在那里按
Ctrl-C 停止。Banyan 已在运行时再次启动只会打开浏览器。

### 4. 选择 AI

打开菜单（⋯）›**AI**。每个 AI 会显示是否可用（已安装并已登录）和它的两个模型：一个写大纲、讲解和回答，另一个做判断和笔记。
选一个，下一个请求就用它；不可用的会说明原因，不能选。Banyan 默认用 Claude；所选的 AI 没登录时 Banyan 仍会启动，好让你在这里换。

### 5. 你的数据

全部在一个文件夹里：macOS 是 `~/Library/Application Support/Banyan`，Windows 是 `%APPDATA%\Banyan`，Linux 是
`~/.local/share/banyan`。

- `knowledge/`：Banyan 学到的知识，Markdown 文件，可以直接看、直接改（每个主题一个文件夹）。
- `banyan.db`：主题、大纲、回答和笔记。
- `banyan.env`：设置，含让浏览器登录的 token，不要外传。
- `models.yaml`：每个 AI 的两个模型，改它就能换模型，改完重启 Banyan。
- `llm.json`：你在 AI 页面选的是哪个。

备份这个文件夹就能保留你的学习记录。设置 `BANYAN_HOME` 可以把它放到别处。

### 6. 升级

数据不在程序里：zip 里只有程序，你的数据文件夹不会动。

1. 先停掉 Banyan（在它的终端窗口按 Ctrl-C）。
2. 从[最新 Release](https://github.com/ArthurGao/banyan/releases/latest) 下载新的 zip 并解压，用新的 `banyan`
   文件夹替换旧的（或者把旧的删掉）。
3. 像第 3 步那样启动新的，macOS、Windows 第一次启动的那一步也要再做一次。

新版本第一次启动时会自动把 `banyan.db` 升级到新格式；主题、笔记和知识文件夹都还在，`banyan.env`、`models.yaml`、
`llm.json` 也保留。升级后不要再换回旧版本：旧版本读不了新版本升级过的数据库。想留退路，升级前先备份数据文件夹。
