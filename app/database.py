import os
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy import URL, create_engine, event
from sqlalchemy.orm import DeclarativeBase

load_dotenv(Path(__file__).resolve().parents[1] / ".env")


class Base(DeclarativeBase):
    pass


def make_engine(database_url=None):
    url = database_url or os.getenv("DATABASE_URL") or URL.create(
        "postgresql+psycopg",
        username=os.getenv("DB_USER", "wishtrack_user"),
        password=os.getenv("DB_PASSWORD", ""),
        host=os.getenv("DB_HOST", "localhost"),
        port=int(os.getenv("DB_PORT", "5432")),
        database=os.getenv("DB_NAME", "wishtrack"),
    )
    engine = create_engine(url, pool_pre_ping=True)
    if engine.dialect.name == "sqlite":
        @event.listens_for(engine, "connect")
        def sqlite_fks(connection, _):
            connection.execute("PRAGMA foreign_keys=ON")
            # SQLite lower() по умолчанию обрабатывает лишь ASCII; поиск имён
            # должен работать с кириллицей и в тестовой базе.
            connection.create_function("lower", 1, lambda value: value.lower() if value is not None else None, deterministic=True)
    return engine
