# Banyan

Banyan is a personal AI learning system. Enter a topic, get an editable outline, learn it node by
node, branch off into side questions under any node, and end with one self-contained HTML study
guide that merges everything you learned.

Answers are **knowledge-base first**: a question is answered from what you already learned (governed
by [llm-steward](https://github.com/ArthurGao/llm-steward), retrieved by
[lite-rag](https://github.com/ArthurGao/lite-rag)) and only goes to an LLM, with web search, when the
KB is not enough. Claude, GPT, Gemini, DeepSeek and Kimi are all supported through one role layer.

**Two editions.** The server edition is deployed (PostgreSQL, llm-steward). The client edition is a
zip you download, unzip and run on your own computer, answering through the AI command-line tool you are
signed in to (Claude Code, Codex or Antigravity CLI for Gemini), with a local Markdown knowledge base:
see [docs/client.md](docs/client.md). It is built by [packaging/](packaging/README.md).

## Download (client edition)

Latest version: **0.2.2** ([all releases](https://github.com/ArthurGao/banyan/releases),
[latest](https://github.com/ArthurGao/banyan/releases/latest)).

| Computer | Download |
|---|---|
| Mac with Apple silicon (M1 and later) | [banyan-0.2.2-macos-arm64.zip](https://github.com/ArthurGao/banyan/releases/download/client-v0.2.2/banyan-0.2.2-macos-arm64.zip) |
| Windows (64-bit) | [banyan-0.2.2-windows-x64.zip](https://github.com/ArthurGao/banyan/releases/download/client-v0.2.2/banyan-0.2.2-windows-x64.zip) |
| Linux x64 (Ubuntu 22.04+, Debian 12+) | [banyan-0.2.2-linux-x64.zip](https://github.com/ArthurGao/banyan/releases/download/client-v0.2.2/banyan-0.2.2-linux-x64.zip) |

Checksums: [SHA256SUMS](https://github.com/ArthurGao/banyan/releases/download/client-v0.2.2/SHA256SUMS). Unzip, then follow [docs/client.md](docs/client.md) (sign in to
one AI tool first; the builds are unsigned, so macOS and Windows ask once before the first start).
下载后解压，再按 [docs/client.md](docs/client.md) 的中文部分操作。

```
backend/    FastAPI service: learning tree, ask pipeline, LLM role layer, steward client, notes, export
frontend/   React + Vite SPA, responsive for phone, tablet and desktop
docs/       design — read docs/banyan-design.md before writing code
```

Status: v1 (server) and the client edition are built. See `docs/banyan-design.md` §12 for the stages.
