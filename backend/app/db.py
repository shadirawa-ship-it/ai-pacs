from __future__ import annotations

from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import settings

_connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}
engine = create_engine(settings.database_url, pool_pre_ping=True, connect_args=_connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def add_missing_columns() -> list[str]:
    """Minimal forward-only migration: add nullable columns that exist in the
    models but not yet in the database (create_all never alters tables)."""
    from sqlalchemy import inspect, text

    added: list[str] = []
    insp = inspect(engine)
    existing_tables = set(insp.get_table_names())
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            cols = {c["name"]: c for c in insp.get_columns(table.name)}
            have = set(cols)
            if engine.dialect.name == "postgresql":  # relax NOT NULL where the model now allows NULL
                for col in table.columns:
                    if col.name in cols and col.nullable and not cols[col.name]["nullable"] \
                            and not col.primary_key:
                        conn.execute(text(f"ALTER TABLE {table.name} ALTER COLUMN {col.name} DROP NOT NULL"))
                        added.append(f"{table.name}.{col.name} (nullable)")
            for col in table.columns:
                if col.name in have or not col.nullable:
                    continue
                ddl = col.type.compile(dialect=engine.dialect)
                conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl}'))
                added.append(f"{table.name}.{col.name}")
    return added
