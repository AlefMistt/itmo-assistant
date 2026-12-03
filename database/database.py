"""Обёртка над единственным соединением SQLite."""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import aiosqlite

from database.migrations import run_migrations

logger = logging.getLogger(__name__)


class Database:
    """Одно соединение + блокировка.

    SQLite хорошо справляется с одним соединением в небольшом боте. Блокировка
    гарантирует, что транзакции разных пользователей не перемешаются
    (две корутины не смогут «влезть» между INSERT и COMMIT друг друга).
    """

    def __init__(self, path: Path) -> None:
        self._path = path
        self._conn: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = await aiosqlite.connect(self._path)
        conn.row_factory = aiosqlite.Row
        await conn.execute("PRAGMA foreign_keys = ON")
        await conn.execute("PRAGMA journal_mode = WAL")
        await run_migrations(conn)
        self._conn = conn
        logger.info("База данных подключена: %s", self._path)

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[aiosqlite.Connection]:
        """Транзакция: при выходе без ошибок — commit, при исключении — rollback.

        Блокировка не реентерабельна: внутри блока нельзя снова вызывать
        transaction() (в C++ это был бы deadlock на обычном mutex).
        """
        if self._conn is None:
            raise RuntimeError("База данных не подключена")
        async with self._lock:
            try:
                yield self._conn
            except BaseException:
                await self._conn.rollback()
                raise
            else:
                await self._conn.commit()
