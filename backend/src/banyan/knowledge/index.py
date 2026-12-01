"""The SQLite index of the knowledge folder: what each file holds (for filters), an FTS5 trigram
table (for search), the replies of idempotent writes, feedback counts, tombstones of deleted
memories and decided cards, and the files that could not be read. The entries can be rebuilt from
the Markdown files; replies, feedback and tombstones cannot (losing them costs little: a write
replayed under an old key lands on the same id, see `LocalKnowledge._id_for`). Synchronous, used
from a worker thread by `LocalKnowledge`."""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

_SCHEMA = f"""
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS entries (
    id TEXT PRIMARY KEY, collection TEXT NOT NULL, path TEXT NOT NULL UNIQUE, title TEXT,
    status TEXT NOT NULL, tags TEXT NOT NULL, valid_to TEXT, pinned INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL, mtime_ns INTEGER NOT NULL,
    size INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_entries_collection ON entries (collection, status);
CREATE VIRTUAL TABLE IF NOT EXISTS entries_fts USING fts5(id UNINDEXED, title, body,
    tokenize='trigram');
CREATE TABLE IF NOT EXISTS replies (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS feedback (id TEXT PRIMARY KEY, helpful INTEGER NOT NULL DEFAULT 0,
    unhelpful INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS broken (path TEXT PRIMARY KEY, error TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS tombstones (id TEXT PRIMARY KEY, kind TEXT NOT NULL);
INSERT OR IGNORE INTO meta VALUES ('schema', '{SCHEMA_VERSION}');
"""


_HITS = "SELECT e.id, e.title, f.body FROM entries_fts f JOIN entries e ON e.id = f.id"


@dataclass(frozen=True)
class Row:
    id: str
    collection: str
    path: str
    title: str | None
    status: str
    tags: list[str]
    valid_to: str | None
    pinned: bool
    created_at: str
    updated_at: str
    mtime_ns: int
    size: int


@dataclass(frozen=True)
class Hit:
    id: str
    title: str | None
    body: str


class Index:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._db = self._open()

    def _open(self) -> sqlite3.Connection:
        """Opens the index, or rebuilds it empty when it is unreadable or of another schema (the
        files are the truth; `LocalKnowledge` re-scans them)."""
        db: sqlite3.Connection | None = None
        try:
            db = self._connect()
            version = db.execute("SELECT value FROM meta WHERE key = 'schema'").fetchone()
            if version is None or version[0] != str(SCHEMA_VERSION):
                raise sqlite3.DatabaseError(f"index schema {version} is not {SCHEMA_VERSION}")
            return db
        except sqlite3.DatabaseError:
            if db is not None:
                db.close()  # Windows will not delete a file that is still open
            for leftover in (self.path, *self.path.parent.glob(f"{self.path.name}-*")):
                leftover.unlink(missing_ok=True)
            return self._connect()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None)
        db.execute("PRAGMA journal_mode=WAL")
        # The index is derived from the files: a crash may lose its last commits, never the files.
        # NORMAL skips the disk sync per commit, which a first scan of thousands of files pays.
        db.execute("PRAGMA synchronous=NORMAL")
        db.executescript(_SCHEMA)
        return db

    def close(self) -> None:
        self._db.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        self._db.execute("BEGIN IMMEDIATE")
        try:
            yield self._db
        except BaseException:
            self._db.execute("ROLLBACK")
            raise
        self._db.execute("COMMIT")

    # Entries ----------------------------------------------------------------------------------

    def upsert(self, row: Row, body: str) -> None:
        with self.transaction() as db:
            db.execute("DELETE FROM entries WHERE id = ? OR path = ?", (row.id, row.path))
            db.execute("DELETE FROM entries_fts WHERE id = ?", (row.id,))
            db.execute(
                "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row.id, row.collection, row.path, row.title, row.status,
                    json.dumps(row.tags), row.valid_to, int(row.pinned), row.created_at,
                    row.updated_at, row.mtime_ns, row.size,
                ),
            )  # fmt: skip
            db.execute("INSERT INTO entries_fts VALUES (?, ?, ?)", (row.id, row.title or "", body))
            db.execute("DELETE FROM broken WHERE path = ?", (row.path,))

    def remove(self, entry_id: str) -> None:
        with self.transaction() as db:
            db.execute("DELETE FROM entries WHERE id = ?", (entry_id,))
            db.execute("DELETE FROM entries_fts WHERE id = ?", (entry_id,))

    def mark_broken(self, path: str, error: str) -> None:
        with self.transaction() as db:
            db.execute(
                "DELETE FROM entries_fts WHERE id IN (SELECT id FROM entries WHERE path = ?)",
                (path,),
            )
            db.execute("DELETE FROM entries WHERE path = ?", (path,))
            db.execute("INSERT OR REPLACE INTO broken VALUES (?, ?)", (path, error))

    def keep_broken(self, paths: set[str]) -> None:
        """Forgets broken files that are gone or were fixed."""
        for (path,) in self._db.execute("SELECT path FROM broken").fetchall():
            if path not in paths:
                self._db.execute("DELETE FROM broken WHERE path = ?", (path,))

    def broken(self) -> list[str]:
        return [r[0] for r in self._db.execute("SELECT path FROM broken ORDER BY path")]

    def body(self, entry_id: str) -> str:
        found = self._db.execute(
            "SELECT body FROM entries_fts WHERE id = ?", (entry_id,)
        ).fetchone()
        return str(found[0]) if found else ""

    def get(self, entry_id: str) -> Row | None:
        found = self._db.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
        return _row(found) if found else None

    def rows(self, collection: str | None = None) -> list[Row]:
        sql, args = "SELECT * FROM entries", tuple[str, ...]()
        if collection is not None:
            sql, args = sql + " WHERE collection = ?", (collection,)
        return [_row(r) for r in self._db.execute(sql, args).fetchall()]

    def search(
        self,
        expression: str | None,
        likes: list[str],
        *,
        collections: list[str] | None,
        tags: list[str],
        now: str,
        limit: int,
    ) -> list[Hit]:
        """Live entries matching the query, best first: FTS5 matches by BM25, then LIKE matches for
        words too short for the trigram tokenizer. `collections=None` means every collection
        except the ones that hold memories and cards (their names start with `_`)."""
        where = ["e.status = 'active'", "(e.valid_to IS NULL OR e.valid_to > ?)"]
        args: list[Any] = [now]
        if collections is None:
            where.append("e.collection NOT LIKE '\\_%' ESCAPE '\\'")
        else:
            where.append(f"e.collection IN ({', '.join('?' * len(collections))})")
            args += collections
        for tag in tags:
            where.append("EXISTS (SELECT 1 FROM json_each(e.tags) WHERE value = ?)")
            args.append(tag)
        filters = " AND ".join(where)
        hits: list[Hit] = []
        if expression is not None:
            hits += [
                Hit(*r)
                for r in self._db.execute(
                    f"{_HITS} WHERE entries_fts MATCH ? AND {filters}"
                    " ORDER BY bm25(entries_fts) LIMIT ?",
                    [expression, *args, limit],
                ).fetchall()
            ]
        for word in likes:
            if len(hits) >= limit:
                break
            pattern = "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            seen = [h.id for h in hits]
            unseen = f" AND e.id NOT IN ({', '.join('?' * len(seen))})" if seen else ""
            hits += [
                Hit(*r)
                for r in self._db.execute(
                    f"{_HITS} WHERE (f.title LIKE ? ESCAPE '\\' OR f.body LIKE ? ESCAPE '\\')"
                    f" AND {filters}{unseen} LIMIT ?",
                    [pattern, pattern, *args, *seen, limit - len(hits)],
                ).fetchall()
            ]
        return hits[:limit]

    # Replies, feedback, tombstones ------------------------------------------------------------

    def reply(self, key: str) -> Any | None:
        found = self._db.execute("SELECT value FROM replies WHERE key = ?", (key,)).fetchone()
        return json.loads(found[0]) if found else None

    def remember(self, key: str, value: Any) -> None:
        self._db.execute("INSERT OR IGNORE INTO replies VALUES (?, ?)", (key, json.dumps(value)))

    def count_feedback(self, entry_id: str, *, helpful: bool) -> None:
        column = "helpful" if helpful else "unhelpful"
        self._db.execute(
            f"INSERT INTO feedback (id, {column}) VALUES (?, 1)"
            f" ON CONFLICT (id) DO UPDATE SET {column} = {column} + 1",
            (entry_id,),
        )

    def feedback_counts(self, entry_id: str) -> tuple[int, int]:
        found = self._db.execute(
            "SELECT helpful, unhelpful FROM feedback WHERE id = ?", (entry_id,)
        ).fetchone()
        return (found[0], found[1]) if found else (0, 0)

    def bury(self, item_id: str, kind: str) -> None:
        self._db.execute("INSERT OR REPLACE INTO tombstones VALUES (?, ?)", (item_id, kind))

    def buried(self, item_id: str) -> str | None:
        found = self._db.execute("SELECT kind FROM tombstones WHERE id = ?", (item_id,)).fetchone()
        return str(found[0]) if found else None


def _row(r: tuple[Any, ...]) -> Row:
    return Row(
        id=r[0], collection=r[1], path=r[2], title=r[3], status=r[4], tags=json.loads(r[5]),
        valid_to=r[6], pinned=bool(r[7]), created_at=r[8], updated_at=r[9], mtime_ns=r[10],
        size=r[11],
    )  # fmt: skip
