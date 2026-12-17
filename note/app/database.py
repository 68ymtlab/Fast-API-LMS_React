from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker, DeclarativeBase

from .config import settings


_IS_SQLITE = settings.database_url.startswith("sqlite")

# SQLite のロックで待つ秒数。待ってもロックが取れないときだけ「database is locked」になる
SQLITE_BUSY_TIMEOUT_SECONDS = 15

engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False, "timeout": SQLITE_BUSY_TIMEOUT_SECONDS} if _IS_SQLITE else {},
)


if _IS_SQLITE:
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, connection_record) -> None:  # noqa: ARG001
        """接続のたびに、同時の読み書きに強い設定にする。
        - WAL: 書き込み中でも読める(読む側が書く側を待たない)。同時のアップロードで止まりにくくなる
        - busy_timeout: ロックが空くまで待つ(すぐに「database is locked」にしない)
        - synchronous=NORMAL: WAL のときの推奨。停電でも DB は壊れない(直前の数件が失われうる)
        WAL では app.db のほかに app.db-wal / app.db-shm ができる。バックアップは backup/run.sh が両方を扱う"""
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute(f"PRAGMA busy_timeout={SQLITE_BUSY_TIMEOUT_SECONDS * 1000}")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


@contextmanager
def get_session() -> Iterator[SessionLocal]:  # type: ignore[name-defined]
    session = SessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()