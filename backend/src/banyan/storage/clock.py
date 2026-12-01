"""The one clock Banyan compares times with: the application's, in UTC. Not the database's: SQLite
(client edition) has no time zones, and the API, worker and database run on one host in both
editions."""

from datetime import UTC, datetime


def utcnow() -> datetime:
    return datetime.now(UTC)
