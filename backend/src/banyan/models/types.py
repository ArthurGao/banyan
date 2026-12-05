"""Column types that keep their PostgreSQL form on the server edition and work on SQLite (the client
edition): JSONB → JSON, arrays → JSON lists, and datetimes that always come back aware UTC."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ARRAY, JSON, DateTime, Interval, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator, TypeEngine

Json = JSON().with_variant(JSONB(), "postgresql")
# The same, but Python None is SQL NULL (not JSON `null`), so `IS NULL` finds it.
NullableJson = JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql")
# `text[]` on PostgreSQL, a JSON list elsewhere.
StrList = JSON().with_variant(ARRAY(Text), "postgresql")


class UuidList(TypeDecorator[list[uuid.UUID]]):
    """`uuid[]` on PostgreSQL, a JSON list of strings elsewhere; always `list[UUID]` in Python."""

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect: Dialect) -> TypeEngine[Any]:
        if dialect.name == "postgresql":
            return dialect.type_descriptor(ARRAY(Uuid))
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: list[uuid.UUID] | None, dialect: Dialect) -> Any:
        if value is None or dialect.name == "postgresql":
            return value
        return [str(v) for v in value]

    def process_result_value(self, value: Any, dialect: Dialect) -> list[uuid.UUID] | None:
        if value is None or dialect.name == "postgresql":
            return value  # type: ignore[no-any-return]
        return [uuid.UUID(v) for v in value]


class UtcDateTime(TypeDecorator[datetime]):
    """`timestamptz` on PostgreSQL. SQLite keeps no offset, so values are stored as naive UTC and
    read back with UTC attached. A naive value is refused: its time zone would be a guess."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError(f"naive datetime {value!r}: pass an aware (UTC) datetime")
        if dialect.name == "postgresql":
            return value
        return value.astimezone(UTC).replace(tzinfo=None)

    def coerce_compared_value(self, op: Any, value: Any) -> TypeEngine[Any]:
        # `column + timedelta` is datetime arithmetic: the operand is an interval, not a datetime.
        # PostgreSQL only: SQLite has no interval type, so Banyan does date arithmetic in Python.
        if isinstance(value, timedelta):
            return Interval()
        return self

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is not None and value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value
