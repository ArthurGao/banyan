"""Declarative base: every table has a UUIDv7 `id`, `created_at` and `updated_at` (design §4)."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import Enum, Uuid, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from banyan.ids import uuid7
from banyan.models.types import UtcDateTime
from banyan.storage.clock import utcnow

__all__ = ["Base", "enum_column", "utcnow"]


def enum_column(enum: type[StrEnum], name: str) -> Enum:
    """VARCHAR + CHECK storing the enum values; the StrEnum is the source of truth."""
    return Enum(
        enum,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=32,
        values_callable=lambda e: [m.value for m in e],
    )


class Base(DeclarativeBase):
    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime, server_default=func.now(), default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime, server_default=func.now(), default=utcnow, onupdate=utcnow
    )
