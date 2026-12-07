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


def run_migrations() -> None:
    if context.is_offline_mode():
        raise RuntimeError("offline (SQL script) migrations are not supported")
    given = context.config.attributes.get("engine")
    owned = not isinstance(given, Engine)
    if isinstance(given, Engine):
        engine = given
    else:  # developer path: no pre-migration backup, see the backup runbook
        from card_market_tracker.infrastructure.config import load_settings

        engine = create_db_engine(database_path(load_settings().data_dir))
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection,
                target_metadata=Base.metadata,
                render_as_batch=True,  # SQLite: ALTER via table copy
                transactional_ddl=True,  # the engine emits BEGIN; DDL rolls back on failure
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        if owned:
            engine.dispose()


run_migrations()
