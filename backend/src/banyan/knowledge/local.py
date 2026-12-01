"""`LocalKnowledge`: the `StewardClient` Protocol over a folder of Markdown files (design §14, spec
docs/superpowers/specs/2026-12-01-client-edition-design.md §4 D2).

Layout under the root: `topic-<id>/<entry id>.md` (a collection is a folder, named as steward's
collection would be), `_candidates/<id>.md` (high-risk proposals waiting for the learner),
`_memory/<id>.md`, and the derived index `.banyan-index.sqlite`. Every call runs in a worker thread
under one lock (single process, single user); a file-system or index failure is
`StewardUnavailable`, so a job retries it, and a bad request is `StewardRejected(400)`.
"""

import asyncio
import dataclasses
import os
import re
import sqlite3
import time
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Any

from banyan.ids import uuid7
from banyan.knowledge import files, query
from banyan.knowledge.index import Index, Row
from banyan.steward.client import (
    Candidate,
    EpisodeMessage,
    ItemKind,
    Memory,
    Page,
    ProposedEntry,
    RetrievalItem,
    RetrievalResult,
    Risk,
    StewardHealth,
    StewardRejected,
    StewardUnavailable,
    keyset_page,
)
from banyan.storage.clock import utcnow

INDEX_FILE = ".banyan-index.sqlite"
CANDIDATES = "_candidates"
MEMORY = "_memory"
DEFAULT_TOP_K = 50
TOPIC_PREFIX = "topic-"  # collection_name(): only these folders are knowledge (design §14)
CHARS_PER_TOKEN = 4  # the pipeline's estimate (banyan.pipeline.types), for token_budget
# Ids of items written under an Idempotency-Key: a retry after a crash lands on the same file.
_KEYED = uuid.UUID("6f1d8c2e-6c55-4f0b-9a57-2b7e8d1b6a10")
_COLLECTION = re.compile(r"^[a-z0-9][a-z0-9-]*$")
_VALID_TO = "valid_to:"


def _now() -> str:
    return utcnow().isoformat()


def _newest(row: Row) -> tuple[str, str]:
    """Creation order. Not the id alone: a uuid7 is ordered only to the millisecond."""
    return (row.created_at, row.id)


def _id_for(key: str) -> str:
    return str(uuid.uuid5(_KEYED, key))


def _tags(meta: dict[str, Any]) -> list[str]:
    value = meta.get("tags") or []
    return [value] if isinstance(value, str) else [str(t) for t in value]  # `tags: rust` is one


def _scanned(folder: str) -> bool:
    """Topic folders are knowledge; anything else the learner keeps there is left alone."""
    return folder.startswith(TOPIC_PREFIX) or folder in (MEMORY, CANDIDATES)


def _check_collection(name: str) -> None:
    if not _COLLECTION.match(name):
        raise StewardRejected(400, f"collection name {name!r} is not a folder name")


def _read(path: Path) -> files.Doc:
    """A file Banyan reads back; one broken by hand names itself in the error."""
    try:
        return files.parse(path.read_text(encoding="utf-8"))
    except (files.BadFile, UnicodeDecodeError) as exc:
        raise files.BadFile(f"{path}: {exc}") from exc


class LocalKnowledge:
    def __init__(self, root: Path, *, rescan_s: float = 2.0) -> None:
        self.root = root
        self.rescan_s = rescan_s
        root.mkdir(parents=True, exist_ok=True)
        self._index = Index(root / INDEX_FILE)
        self._lock = asyncio.Lock()
        self._scanned_at: float | None = None  # monotonic; None: not since this process started

    async def aclose(self) -> None:
        self._index.close()

    async def _run[T](self, call: Callable[..., T], *args: Any) -> T:
        """One call at a time, off the event loop. The folder failing, or a file Banyan must read
        being broken by hand, is temporary (`StewardUnavailable`: a job retries, a page says so)."""
        async with self._lock:
            try:
                return await asyncio.to_thread(call, *args)
            except (OSError, sqlite3.Error, files.BadFile) as exc:
                raise StewardUnavailable(f"knowledge folder: {exc}") from exc

    def _once[T](self, key: str, make: Callable[[], T]) -> T:
        """Steward's Idempotency-Key: the first answer under a key is the answer for good."""
        replayed = self._index.reply(key)
        if replayed is not None:
            return replayed  # type: ignore[no-any-return]
        made = make()
        self._index.remember(key, made)
        return made

    # Health and collections -----------------------------------------------------------------

    async def health(self) -> StewardHealth:
        """`error` when the folder cannot be written; `degraded` while some file is unreadable
        (it is skipped, the rest is served)."""
        if not os.access(self.root, os.W_OK):
            return "error"
        return "degraded" if await self._run(self._broken) else "ok"

    def _broken(self) -> list[str]:
        self._sync()
        return self._index.broken()

    async def ensure_collection(
        self, name: str, *, review_policy: dict[str, str], idempotency_key: str
    ) -> str:
        _check_collection(name)
        await self._run((self.root / name).mkdir, 0o777, False, True)
        return name

    # Entries --------------------------------------------------------------------------------

    async def create_entry(
        self,
        collection_id: str,
        *,
        title: str,
        content: str,
        tags: list[str],
        risk_level: Risk,
        idempotency_key: str,
    ) -> ProposedEntry:
        _check_collection(collection_id)
        reply = await self._run(
            self._once, idempotency_key,
            lambda: self._create_entry(
                _id_for(idempotency_key), collection_id, title, content, tags, risk_level
            ),
        )  # fmt: skip
        return ProposedEntry(reply["entry_id"], reply["candidate_id"])

    def _create_entry(
        self, item_id: str, collection: str, title: str, content: str, tags: list[str], risk: Risk
    ) -> dict[str, str | None]:
        meta: dict[str, Any] = {
            "id": item_id, "title": title, "risk_level": risk, "tags": tags, "created_at": _now(),
        }  # fmt: skip
        # Steward keeps high risk for review (design §8.1): a card, not knowledge.
        if risk == "high":
            self._write(CANDIDATES, {**meta, "collection": collection, "reason": None}, content)
            return {"entry_id": None, "candidate_id": item_id}
        self._write(collection, {**meta, "status": "active"}, content)
        return {"entry_id": item_id, "candidate_id": None}

    async def deprecate_entry(self, entry_id: str, *, idempotency_key: str) -> None:
        await self._run(self._deprecate, entry_id)

    def _deprecate(self, entry_id: str) -> None:
        row = self._index.get(entry_id)
        if row is not None:  # None: deleted by hand, nothing left to deprecate (design §14)
            self._patch(row, status="deprecated")

    async def feedback(
        self, retrieval_id: str, item_id: str, *, helpful: bool, note: str | None = None,
        idempotency_key: str,
    ) -> None:  # fmt: skip
        await self._run(self._once, idempotency_key, lambda: self._count(item_id, helpful))

    def _count(self, item_id: str, helpful: bool) -> bool:
        self._index.count_feedback(item_id, helpful=helpful)
        return True

    async def feedback_counts(self, entry_id: str) -> tuple[int, int]:
        """(helpful, unhelpful) for an entry."""
        return await self._run(self._index.feedback_counts, entry_id)

    # Retrieval ------------------------------------------------------------------------------

    async def retrieve(
        self,
        query: str,
        *,
        user_id: str,
        collections: list[str] | None = None,
        tags: list[str] | None = None,
        include_memory: bool = True,
        top_k: int | None = None,
        token_budget: int | None = None,
        as_context: bool = False,
    ) -> RetrievalResult:
        items = await self._run(
            self._scan_then_retrieve, query, collections, tags or [], top_k, include_memory,
            token_budget,
        )  # fmt: skip
        return RetrievalResult(retrieval_id=str(uuid7()), items=items, context=None)

    def _scan_then_retrieve(
        self,
        question: str,
        collections: list[str] | None,
        tags: list[str],
        top_k: int | None,
        include_memory: bool,
        token_budget: int | None = None,
    ) -> list[RetrievalItem]:
        self._sync()
        found = self._retrieve(question, collections, tags, top_k, budget=token_budget)
        return (self._remembered(question) if include_memory else []) + found

    def _retrieve(
        self,
        question: str,
        collections: list[str] | None,
        tags: list[str],
        top_k: int | None,
        kind: ItemKind = "entry",
        budget: int | None = None,
    ) -> list[RetrievalItem]:
        terms = query.match_terms(question)
        expression = query.fts_expression(terms)
        likes = query.like_terms(question)
        if expression is None and not likes:
            return []
        hits = self._index.search(
            expression, likes, collections=collections, tags=tags, now=_now(),
            limit=top_k or DEFAULT_TOP_K,
        )  # fmt: skip
        # Rank-based scores in (0, 1]: BM25 values are not comparable across queries.
        max_chars = budget * CHARS_PER_TOKEN if budget else None
        return [
            RetrievalItem(
                hit.id,
                kind,
                "active",
                round(1 / (1 + n), 4),
                hit.title,
                query.excerpt(hit.body, terms + likes, max_chars) if max_chars else hit.body,
            )
            for n, hit in enumerate(hits)
        ]

    # Files ----------------------------------------------------------------------------------

    def _write(
        self, collection: str, meta: dict[str, Any], body: str, *, path: Path | None = None
    ) -> Row:
        """Writes one file and indexes it in the same step, so a retrieval right after sees it.
        The file stays where it is (it may have been renamed by hand) unless `path` moves it."""
        if path is None:
            known = self._index.get(str(meta["id"]))
            path = Path(known.path) if known else self.root / collection / f"{meta['id']}.md"
        files.write_atomic(path, files.render(meta, body))
        return self._index_file(collection, path, meta, body)

    def _patch(self, row: Row, body: str | None = None, **meta: Any) -> Row:
        """Rewrites a file with some frontmatter fields (and maybe the body) changed."""
        doc = _read(Path(row.path))
        return self._write(row.collection, {**doc.meta, **meta}, doc.body if body is None else body)

    def _sync(self) -> None:
        """Brings the index in step with the folder: files edited, added or deleted by hand
        (design §14). At most every `rescan_s`; this process's own writes are indexed at once."""
        now = time.monotonic()
        if self._scanned_at is not None and now - self._scanned_at < self.rescan_s:
            return
        self._scanned_at = now
        known = {row.path: row for row in self._index.rows()}
        seen: set[str] = set()
        # Topics first: a card accepted just before a crash then meets its entry (see below).
        folders = [p for p in self.root.iterdir() if p.is_dir() and _scanned(p.name)]
        for folder in sorted(folders, key=lambda p: (p.name.startswith("_"), p.name)):
            for path in sorted(folder.glob("*.md")):
                if path.name.startswith("."):
                    continue
                seen.add(str(path))
                try:
                    stat = path.stat()
                    row = known.get(str(path))
                    if row and (row.mtime_ns, row.size) == (stat.st_mtime_ns, stat.st_size):
                        continue
                    self._index_from_disk(folder.name, path)
                except OSError as exc:  # locked, gone meanwhile, read-only: skip this one file
                    self._index.mark_broken(str(path), f"{path}: {exc}")
        for gone in known.keys() - seen:
            self._index.remove(known[gone].id)
        self._index.keep_broken(seen)

    def _index_from_disk(self, collection: str, path: Path) -> None:
        try:
            doc = _read(path)
        except files.BadFile as exc:
            self._index.mark_broken(str(path), str(exc))
            return
        if doc.id is not None:
            twin = self._index.get(doc.id)
            if twin is not None and twin.path != str(path) and Path(twin.path).exists():
                if collection == CANDIDATES and not twin.collection.startswith("_"):
                    # Accepted, then the process died before the card file was removed.
                    self._unlink_and_bury(dataclasses.replace(twin, path=str(path)), CANDIDATES)
                else:  # a copy made by hand: the first file keeps the id
                    self._index.mark_broken(str(path), f"{path}: same id as {twin.path}")
                return
            self._index_file(collection, path, doc.meta, doc.body)
        elif collection.startswith("_"):  # memories and cards are only written by Banyan
            self._index.mark_broken(str(path), "no id in the frontmatter")
        else:  # a note written by hand: adopt it once, giving it an id
            heading = next(
                (ln[2:].strip() for ln in doc.body.splitlines() if ln.startswith("# ")), None
            )
            title = doc.meta.get("title") or heading or path.stem
            meta = {
                **doc.meta, "id": str(uuid7()), "title": title,
                "status": doc.meta.get("status", "active"), "tags": doc.meta.get("tags") or [],
                "created_at": _now(),
            }  # fmt: skip
            self._write(collection, meta, doc.body, path=path)

    def _index_file(self, collection: str, path: Path, meta: dict[str, Any], body: str) -> Row:
        stat = path.stat()
        tags = _tags(meta)
        tagged = next((t[len(_VALID_TO) :] for t in tags if t.startswith(_VALID_TO)), None)
        row = Row(
            id=str(meta["id"]), collection=collection, path=str(path),
            title=meta.get("title"), status=str(meta.get("status", "active")), tags=tags,
            # A `valid_to:` field written by hand wins over the tag Banyan writes (design §8.2).
            valid_to=str(meta["valid_to"]) if meta.get("valid_to") else tagged,
            pinned=bool(meta.get("pinned", False)), created_at=str(meta.get("created_at", "")),
            updated_at=str(meta.get("updated_at", meta.get("created_at", ""))),
            mtime_ns=stat.st_mtime_ns, size=stat.st_size,
        )  # fmt: skip
        self._index.upsert(row, body)
        return row

    # Memories (design §8.5; spec D5: written by the learner, never extracted) ---------------

    async def submit_episode(
        self, *, user_id: str, messages: list[EpisodeMessage], idempotency_key: str
    ) -> str:
        return await self._run(self._once, idempotency_key, lambda: str(uuid7()))

    async def add_memory(
        self, user_id: str, content: str, *, pinned: bool = False, idempotency_key: str
    ) -> Memory:
        return await self._run(self._add_memory, content, pinned, idempotency_key)

    def _add_memory(self, content: str, pinned: bool, key: str) -> Memory:
        def make() -> str:
            now = _now()
            meta = {
                "id": _id_for(key), "pinned": pinned, "memory_type": "fact",
                "created_at": now, "updated_at": now,
            }  # fmt: skip
            return self._write(MEMORY, meta, content).id

        return self._memory(self._once(key, make))

    async def update_memory(self, memory_id: str, content: str, *, idempotency_key: str) -> Memory:
        return await self._run(self._change_memory, memory_id, {"body": content})

    async def set_memory_pinned(
        self, memory_id: str, pinned: bool, *, idempotency_key: str
    ) -> Memory:
        return await self._run(self._change_memory, memory_id, {"pinned": pinned})

    def _change_memory(self, memory_id: str, change: dict[str, Any]) -> Memory:
        self._patch(self._live(memory_id, MEMORY), **change, updated_at=_now())
        return self._memory(memory_id)

    async def list_memories(
        self, user_id: str, *, cursor: str | None = None, limit: int = 50
    ) -> Page[Memory]:
        memories = await self._run(self._memories)
        return keyset_page(memories, cursor, limit)

    def _memories(self) -> list[Memory]:
        self._sync()
        rows = sorted(self._index.rows(MEMORY), key=_newest, reverse=True)
        return [self._view(row) for row in rows]

    async def delete_memory(self, memory_id: str, *, idempotency_key: str) -> None:
        await self._run(self._delete_memory, memory_id)

    def _delete_memory(self, memory_id: str) -> None:
        row = self._live(memory_id, MEMORY)
        self._index.remove(memory_id)
        self._unlink_and_bury(row, MEMORY)

    def _memory(self, memory_id: str) -> Memory:
        return self._view(self._live(memory_id, MEMORY))

    def _view(self, row: Row) -> Memory:
        return Memory(
            row.id, self._index.body(row.id), "fact", row.pinned,
            datetime.fromisoformat(row.created_at), datetime.fromisoformat(row.updated_at),
        )  # fmt: skip

    def _remembered(self, question: str) -> list[RetrievalItem]:
        """Pinned memories first, always (owner: "always apply"); others when they match."""
        pinned = sorted(
            (r for r in self._index.rows(MEMORY) if r.pinned), key=_newest, reverse=True
        )
        items = [
            RetrievalItem(r.id, "memory", "active", 1.0, None, self._index.body(r.id))
            for r in pinned
        ]
        taken = {i.id for i in items}
        matching = self._retrieve(question, [MEMORY], [], None, kind="memory")
        return items + [i for i in matching if i.id not in taken]

    # Cards: high-risk proposals waiting for the learner (design §8.5) -------------------------

    async def list_candidates(
        self, user_id: str, *, cursor: str | None = None, limit: int = 50
    ) -> Page[Candidate]:
        cards = await self._run(self._cards)
        return keyset_page(cards, cursor, limit)

    def _cards(self) -> list[Candidate]:
        self._sync()
        cards = []
        for row in sorted(self._index.rows(CANDIDATES), key=_newest):
            doc = _read(Path(row.path))
            cards.append(
                Candidate(
                    row.id,
                    row.title or "",
                    doc.body,
                    doc.meta.get("reason"),
                    doc.meta.get("risk_level", "high"),
                    datetime.fromisoformat(row.created_at),
                    None,
                )
            )
        return cards

    async def decide_candidate(
        self, candidate_id: str, *, accept: bool, user_id: str, note: str | None = None,
        idempotency_key: str,
    ) -> None:  # fmt: skip
        await self._run(self._decide, candidate_id, accept)

    def _decide(self, card_id: str, accept: bool) -> None:
        card = self._live(card_id, CANDIDATES)
        if accept:  # the card becomes an entry of its collection, same id
            doc = _read(Path(card.path))
            collection = str(doc.meta["collection"])
            meta = {
                "id": card_id, "title": card.title, "status": "active", "tags": card.tags,
                "risk_level": doc.meta.get("risk_level", "high"), "created_at": _now(),
            }  # fmt: skip
            self._write(collection, meta, doc.body, path=self.root / collection / f"{card_id}.md")
        else:
            self._index.remove(card_id)
        self._unlink_and_bury(card, CANDIDATES)

    # Shared ---------------------------------------------------------------------------------

    def _live(self, item_id: str, collection: str) -> Row:
        """A memory or card that exists: 409 once deleted or decided, 404 when never known."""
        row = self._index.get(item_id)
        if row is not None and row.collection == collection:
            return row
        if self._index.buried(item_id) == collection:
            raise StewardRejected(409, f"{item_id} is deleted or decided already")
        raise StewardRejected(404, f"no such item {item_id}")

    def _unlink_and_bury(self, row: Row, collection: str) -> None:
        Path(row.path).unlink(missing_ok=True)
        self._index.bury(row.id, collection)
