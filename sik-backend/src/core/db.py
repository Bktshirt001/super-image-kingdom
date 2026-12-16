"""SQLite 引擎、PRAGMA、唯一写入口。

设计约束（对应 backend-doc/11）：
  1. 单进程、单写者、单文件；
  2. 写锁持有期间禁止网络 await；
  3. 所有写操作必须走 write_session()。
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

_engine: AsyncEngine | None = None
_write_lock: asyncio.Lock | None = None


def _apply_pragmas(dbapi_conn, _record) -> None:  # noqa: ANN001
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA foreign_keys=ON")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.execute("PRAGMA temp_store=MEMORY")
    cur.close()


def create_engine(db_path: Path) -> AsyncEngine:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path.as_posix()}",
        connect_args={"timeout": 5},
        pool_pre_ping=True,
    )
    event.listen(engine.sync_engine, "connect", _apply_pragmas)
    return engine


def init_engine(db_path: Path) -> AsyncEngine:
    global _engine, _write_lock
    if _engine is None:
        _engine = create_engine(db_path)
        _write_lock = asyncio.Lock()
    return _engine


def get_engine() -> AsyncEngine:
    if _engine is None:
        raise RuntimeError("engine 未初始化，请先调用 init_engine()")
    return _engine


def get_write_lock() -> asyncio.Lock:
    if _write_lock is None:
        raise RuntimeError("write lock 未初始化，请先调用 init_engine()")
    return _write_lock


@asynccontextmanager
async def write_session() -> AsyncIterator[AsyncSession]:
    """所有写操作的唯一入口：独占写锁 + 单事务提交。"""
    engine = get_engine()
    lock = get_write_lock()
    async with lock:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise


@asynccontextmanager
async def read_session() -> AsyncIterator[AsyncSession]:
    """读操作不进写锁，允许并发。"""
    engine = get_engine()
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        yield session


async def table_exists(name: str) -> bool:
    async with read_session() as session:
        row = await session.execute(
            text("SELECT 1 FROM sqlite_master WHERE type='table' AND name=:n"),
            {"n": name},
        )
        return row.first() is not None


async def dispose() -> None:
    global _engine, _write_lock
    if _engine is not None:
        await _engine.dispose()
    _engine = None
    _write_lock = None
