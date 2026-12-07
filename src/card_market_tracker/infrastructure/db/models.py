"""Declarative base for all tables. Catalog models arrive in INC-01-03.

Alembic autogenerate compares against `Base.metadata` (`test_models_match_migrations`).
"""

from __future__ import annotations

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase

# Stable constraint names, so migrations can drop and recreate them on SQLite.
NAMING_CONVENTION = {
    # column_0_N: every column of a composite key, so names never collide.
    "ix": "ix_%(column_0_N_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",  # CHECKs need an explicit name
    "fk": "fk_%(table_name)s_%(column_0_N_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
