# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Decided before init, in `AGENTS.md` and `docs/banyan-design.md` §3: React 18 + Vite + TypeScript (strict),
Tailwind, shadcn/ui, TanStack Query, React Router, vite-plugin-pwa; FastAPI backend. The frontend is a
responsive PWA served from the same host over Tailscale, installable on phone and iPad.

## Users

One user: the owner, a senior software engineer who learns technical subjects (programming, architecture,
cloud, AI) in long sitting-down sessions on a desktop or laptop. The phone and iPad are secondary: re-reading
notes, asking a quick question, checking bulk-generation progress. Nobody else uses the product in v1
(no accounts, one API token).

## Product Purpose

Banyan replaces "learn a topic by chatting with Claude or GPT" with a persistent knowledge tree: a topic
becomes an editable outline, each node gets a main explanation, questions open branches under the node
instead of derailing the main thread, every node keeps structured notes, and the whole topic exports as one
self-contained HTML study guide. Questions are answered knowledge-base first: what was already learned is
retrieved through llm-steward, a cheap model judges whether that is enough, and only then does a stronger
model answer, with web search when freshness demands it. Success: branches never clutter the main line,
each call carries only relevant context, token spend drops measurably as the KB grows, and the learner ends
with notes they did not have to assemble by hand.

## Positioning

KB-first routing with visible provenance. Every answer says where it came from (`kb` / `llm` / `web` /
`mixed`), which pipeline path it took, which model answered, and what it cost, and the usage page shows how
much the knowledge base saved. A chat product cannot truthfully claim this; it has no governed knowledge
base and no per-answer path to show.

## Operating Context

- Learning sessions are long and reading-heavy: Markdown explanations with code blocks and shell commands,
  occasional math (KaTeX), lists and tables. Code and commands are frequent because the topics are
  technical.
- Three breakpoints in design §11.1: three panes at ≥1200px (outline | node explanation + branches | notes
  preview), two panes at 768–1199px (outline in a drawer), one pane below 768px with drill-down routes
  (topic → node → branch) and the outline in a bottom sheet.
- Streaming answers over SSE: a status line shows the current step ("checking knowledge base…",
  "searching the web…"); the stream can be aborted.
- Bulk explanation generation runs in the background; a progress bar (done / total, tokens used / budget)
  with pause, resume, cancel and "add budget" sits at the top of the topic page; nodes show "generating" or
  "failed, retry".
- Memory candidates about the learner (level, preferences, weak spots) arrive from steward and are
  confirmed or rejected as cards from a badge in the top bar.
- The exported HTML study guide is rendered by the backend from stored notes (Jinja2, no LLM), one
  self-contained file with inline CSS/JS, light and dark; its visual tokens should match the app.
- Runs on the owner's machine behind Tailscale; the API token is entered once and kept in local storage.

## Capabilities and Constraints

- Entities (design §1): Topic, Node (tree, max 3 levels), Explanation (first assistant message on the
  `main` branch), Branch, Path, Node notes, Instructions (per-topic user settings), Memory, KB entry.
- Outline tree: progress state (not started / in progress / done), drag to reorder, insert a prerequisite
  node before the current one.
- Node page: explanation first, branch list below, "ask here" creates a branch.
- Messages: source badge, citation list (steward entry ids, URLs), feedback buttons ("wrong",
  "incomplete") reachable with a thumb on a phone.
- New topic is a code-driven conversation: topic → fixed clarifying questions → outline → edit and confirm
  → choose how explanations are generated (`prefetch` default, `all` with an estimate first, `manual`).
- Quick ask: a global input; after submit the UI shows which node the question was filed under and lets
  the user change it; with no fitting node it offers to add one.
- Usage page per topic: KB hit rate, tokens per role, estimated savings.
- UI language: Chinese and English, switchable (owner decision 2026-11-12). Technical terms (KB, Service,
  token, model names) stay in English in both languages. Code comments and logs are English regardless.
- Accessibility rules already fixed in `frontend/AGENTS.md`: keyboard navigation for the outline tree,
  visible focus, touch targets ≥44px; theme via CSS variables with `prefers-color-scheme` and a manual
  `data-theme` override.
- Not in v1: multi-user, billing, offline use, importing Claude/ChatGPT history, a Banyan MCP server.
- Undecided (design §13): default explanation mode, whether deleting a node deprecates its KB entries,
  memory review before activation. Do not design UI that presumes an answer.

## Brand Commitments

- Name: Banyan (榕树). The metaphor is binding: a trunk that keeps growing aerial roots which touch the
  ground and become new supports — the outline is the trunk, branches are roots that strengthen it.
- Visual direction recommended by the agent on 2026-11-12 from three comps (not chosen by the owner then), confirmed by the owner on 2026-11-13 after seeing the built frontend, and recorded in the project KB
  (`projects/banyan/README.md`, decisions table): warm-humanist owns palette and type with a banyan-green
  accent; the accent means one thing only, "this came from the knowledge base". Swiss-grid lends local
  discipline (numbered outline, 1px hairlines, flush-left). Not Anthropic's cream-and-terracotta palette or
  fonts. The direction contract itself is written in new-work, not here.
- Voice: plain, direct, second person; Chinese UI copy with English technical terms; no marketing tone
  inside the app.

## Evidence on Hand

- `docs/banyan-design.md` (v0.3): full product and technical design, Chinese.
- `AGENTS.md`, `backend/AGENTS.md`, `frontend/AGENTS.md`: engineering rules and folder layout.
- Project KB at `~/Docs/Knowledgebase/projects/banyan/`: owner decisions and steward contract lessons.
- Three comparison comps of the three-pane learning page (Design canvas, 2026-11-12), option A recommended by the agent; the owner confirmed it on 2026-11-13.
- No logo, no screenshots, no real topics or notes yet: nothing is built. Sample content in comps and
  mock-ups must be labelled as sample; never present it as the owner's real learning data.

## Product Principles

1. Reading comes first. The explanation column is the product; chrome, badges and controls support it and
   never compete with it for attention.
2. Provenance is visible, not hidden. Source, path, model and cost are first-class UI, because the
   KB-first promise is only credible when it can be seen on every answer.
3. The tree is the memory. Outline position, progress and notes make the learning durable; the UI should
   make "where am I in the tree" obvious on every screen size.
4. Desktop is the primary scene, phone is a real companion. Build the three-pane experience to its full
   depth; the phone gets the same information in drill-down order, not a reduced feature set.
5. Deterministic and honest. Status lines report the actual pipeline step; failures are shown with a retry,
   never masked.

## Accessibility & Inclusion

Keyboard-operable outline tree, visible focus, touch targets ≥44px, text contrast ≥4.5:1 in both themes
(the warm palette makes this a live check, not an assumption). Both UI languages must fit the same layouts
without truncation.
