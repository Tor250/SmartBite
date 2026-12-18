import os
import sqlite3

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from sqlalchemy.engine import Engine


DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./smartbite.db")
_connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=_connect_args, pool_pre_ping=True)
@event.listens_for(Engine, "connect")
def _configure_sqlite(connection, _record):
    if isinstance(connection, sqlite3.Connection):
        # Поиск на кириллице должен совпадать с поведением PostgreSQL.
        connection.create_function("lower", 1, lambda value: value.casefold() if value is not None else None, deterministic=True)


@event.listens_for(engine, "connect")
def _enable_sqlite_foreign_keys(connection, _record):
    # Миграции создают отдельный Engine и управляют пересозданием таблиц сами.
    if isinstance(connection, sqlite3.Connection):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


async def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
