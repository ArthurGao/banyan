# Banyan on your computer (client edition)

[English](#english) · [中文](#中文)

## English

Banyan runs on your own computer and answers through the Claude subscription you are signed in to.
Nothing else to install: no Python, Docker or database.

### 1. Install and sign in to Claude Code

Banyan uses Claude Code, the official CLI, with your own subscription (Pro or Max). Install it from
<https://claude.com/claude-code>, run `claude` in a terminal and type `/login`. Banyan never sees
your credentials.

> Your subscription, your risk: the vendor's terms restrict products that run on consumer
> subscriptions, and heavy use may be rate-limited. Banyan shows this notice once and asks you to
> accept it.

### 2. Download and unzip

From the release page, take the zip for your computer:

| Computer | File |
|---|---|
| Mac with Apple silicon (M1 and later) | `banyan-<version>-macos-arm64.zip` |
| Mac with Intel | `banyan-<version>-macos-x64.zip` |
| Windows | `banyan-<version>-windows-x64.zip` |
| Linux (glibc 2.35 or newer: Ubuntu 22.04+, Debian 12+) | `banyan-<version>-linux-x64.zip` |

Check it against `SHA256SUMS` if you like, then unzip it anywhere. You get a folder `banyan`.

### 3. Start

Open the `banyan` folder and double-click `banyan` on macOS; on Linux run `./banyan/banyan` in a
terminal (a file manager usually starts it without one, and the first start needs one to ask you).
The builds are not signed yet, so the first time:

- **macOS**: run `xattr -dr com.apple.quarantine banyan` in the folder that holds it (this clears every
  file at once; *System Settings → Privacy & Security → Open Anyway* would ask again for each library).
- **Windows**: not usable yet. The zip builds, but answering through Claude Code needs lite-aicli's
  Windows support; until then `banyan start` stops with a message saying so.

The first start shows the notice (type `y`), checks that Claude Code is signed in, and opens your
browser, already signed in. Keep the terminal window open while you study; press Ctrl-C there to stop.
Starting again while Banyan runs only opens the browser.

### 4. Your data

Everything is in one folder: `~/Library/Application Support/Banyan` (macOS), `%APPDATA%\Banyan`
(Windows) or `~/.local/share/banyan` (Linux).

- `knowledge/` — what Banyan learned, as Markdown files you can read and edit (one folder per topic).
- `banyan.db` — topics, outlines, answers and notes.
- `banyan.env` — settings, including the token that signs the browser in; keep it private.
- `roles.yaml` — which Claude model does what; edit it to change models.

Back up the folder to keep your study. Set `BANYAN_HOME` to keep it somewhere else.

## 中文

Banyan 在你自己的电脑上运行，回答走你已登录的 Claude 订阅。不需要另外安装 Python、Docker 或数据库。

### 1. 安装并登录 Claude Code

Banyan 通过官方的 Claude Code 使用你自己的订阅（Pro 或 Max）。从 <https://claude.com/claude-code> 安装，在终端运行
`claude`，输入 `/login`。Banyan 不会接触你的登录凭据。

> 订阅是你的，风险也是你的：厂商条款限制在个人订阅上运行的产品，用得多可能被限流。Banyan 第一次启动时会显示这段说明，
> 由你确认。

### 2. 下载并解压

在 Release 页面下载适合你电脑的 zip（见上表：Apple 芯片的 Mac 用 `macos-arm64`，Intel 的 Mac 用 `macos-x64`，Windows 用
`windows-x64`，Linux 用 `linux-x64`，需要 glibc 2.35 以上，即 Ubuntu 22.04+、Debian 12+），可以用 `SHA256SUMS` 校验，然后解压到任意位置，得到一个 `banyan` 文件夹。

### 3. 启动

macOS 上打开 `banyan` 文件夹双击 `banyan`；Linux 上请在终端运行 `./banyan/banyan`（文件管理器通常不带终端启动，而第一次启动
需要在终端里确认）。目前没有签名，第一次：

- **macOS**：在它所在的目录运行 `xattr -dr com.apple.quarantine banyan`（一次放行所有文件；"系统设置 → 隐私与安全性 → 仍要打开"
  会对每个库再问一遍）。
- **Windows**：暂时还不能用。zip 能构建，但经 Claude Code 回答要等 lite-aicli 支持 Windows；在那之前 `banyan start` 会给出提示并退出。

第一次启动会显示风险说明（输入 `y`），检查 Claude Code 是否已登录，然后自动打开浏览器并已登录。学习时保持终端窗口开着，在那里按
Ctrl-C 停止。Banyan 已在运行时再次启动只会打开浏览器。

### 4. 你的数据

全部在一个文件夹里：macOS 是 `~/Library/Application Support/Banyan`，Windows 是 `%APPDATA%\Banyan`，Linux 是
`~/.local/share/banyan`。

- `knowledge/`：Banyan 学到的知识，Markdown 文件，可以直接看、直接改（每个主题一个文件夹）。
- `banyan.db`：主题、大纲、回答和笔记。
- `banyan.env`：设置，含让浏览器登录的 token，不要外传。
- `roles.yaml`：哪个 Claude 模型做什么，改它就能换模型。

备份这个文件夹就能保留你的学习记录。设置 `BANYAN_HOME` 可以把它放到别处。
