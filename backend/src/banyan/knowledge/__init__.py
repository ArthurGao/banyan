"""The local knowledge base of the client edition: Markdown files and a SQLite FTS5 index behind the
same `StewardClient` Protocol that llm-steward implements on the server edition (design §14)."""

from banyan.knowledge.local import LocalKnowledge

__all__ = ["LocalKnowledge"]
