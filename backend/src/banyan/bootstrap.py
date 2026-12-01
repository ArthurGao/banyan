"""Bring a database to the current schema: Alembic on PostgreSQL (server edition); on SQLite (client
edition) `create_all` + stamp head the first time and Alembic after that.

The PostgreSQL revisions before `SQLITE_BASELINE` never run on SQLite. Every revision after it must:
`env.py` turns on `render_as_batch` for SQLite, and data steps check the dialect.
"""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import make_url

from banyan.models import Base
from banyan.storage.db import is_sqlite

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
# The oldest revision a SQLite database can be at: SQLite support starts here.
SQLITE_BASELINE = "0010"


def alembic_config(database_url: str, schema: str) -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS_DIR))
    # Passed as objects, not ini options: no ConfigParser escaping; read by migrations/env.py.
    cfg.attributes["database_url"] = database_url
    cfg.attributes["schema"] = schema
    return cfg


def ensure_schema(database_url: str, schema: str) -> None:
    """The database at head. Synchronous (Alembic runs its own event loop in env.py)."""
    cfg = alembic_config(database_url, schema)
    if is_sqlite(database_url) and _create_all_if_new(database_url):
        command.stamp(cfg, "head")
        return
    command.upgrade(cfg, "head")


def _create_all_if_new(database_url: str) -> bool:
    """SQLite: head's tables when the file has no Alembic version yet; True when it made them."""
    engine = create_engine(make_url(database_url).set(drivername="sqlite"))
    try:
        with engine.begin() as conn:
            if inspect(conn).has_table("alembic_version"):
                return False
            Base.metadata.create_all(conn)
            return True
    finally:
        engine.dispose()
