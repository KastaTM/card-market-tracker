"""Alembic environment. Always runs online on an engine from `create_db_engine`.

`cmt db upgrade` passes its engine through `config.attributes["engine"]`. Run from
the repo (`uv run alembic ...`, `alembic.ini`), the engine is built from settings.
Either way every connection carries the ADR-0002 PRAGMAs.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import Engine

from card_market_tracker.infrastructure.db.engine import create_db_engine, database_path
from card_market_tracker.infrastructure.db.models import Base


def _engine() -> Engine:
    engine = context.config.attributes.get("engine")
    if isinstance(engine, Engine):
        return engine
    from card_market_tracker.infrastructure.config import load_settings

    return create_db_engine(database_path(load_settings().data_dir))


def run_migrations() -> None:
    if context.is_offline_mode():
        raise RuntimeError("offline (SQL script) migrations are not supported")
    with _engine().connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            render_as_batch=True,  # SQLite: ALTER via table copy
        )
        with context.begin_transaction():
            context.run_migrations()


run_migrations()
