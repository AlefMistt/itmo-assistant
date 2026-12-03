"""Репозиторий пользователей: единственное место, где пишется SQL про users."""
from __future__ import annotations

import aiosqlite

from database.database import Database
from database.models import User

_SELECT_USER = (
    "SELECT id, telegram_id, username, first_name, group_number, timezone FROM users"
)
_NOW = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"


def _row_to_user(row: aiosqlite.Row) -> User:
    return User(
        id=row["id"],
        telegram_id=row["telegram_id"],
        username=row["username"],
        first_name=row["first_name"],
        group_number=row["group_number"],
        timezone=row["timezone"],
    )


class UserRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def get_by_telegram_id(self, telegram_id: int) -> User | None:
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                f"{_SELECT_USER} WHERE telegram_id = ?", (telegram_id,)
            )
            row = await cursor.fetchone()
        return _row_to_user(row) if row else None

    async def upsert(
        self, telegram_id: int, username: str | None, first_name: str | None
    ) -> tuple[User, bool]:
        """Создаёт пользователя или обновляет его имя. Возвращает (user, is_new)."""
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "SELECT id FROM users WHERE telegram_id = ?", (telegram_id,)
            )
            existing = await cursor.fetchone()
            if existing is None:
                cursor = await conn.execute(
                    "INSERT INTO users (telegram_id, username, first_name) VALUES (?, ?, ?)",
                    (telegram_id, username, first_name),
                )
                await conn.execute(
                    "INSERT INTO user_settings (user_id) VALUES (?)", (cursor.lastrowid,)
                )
                is_new = True
            else:
                await conn.execute(
                    f"UPDATE users SET username = ?, first_name = ?, updated_at = {_NOW} "
                    "WHERE telegram_id = ?",
                    (username, first_name, telegram_id),
                )
                is_new = False

        user = await self.get_by_telegram_id(telegram_id)
        assert user is not None  # только что создали / обновили
        return user, is_new

    async def set_group(self, telegram_id: int, group_number: str | None) -> None:
        async with self._db.transaction() as conn:
            await conn.execute(
                f"UPDATE users SET group_number = ?, updated_at = {_NOW} "
                "WHERE telegram_id = ?",
                (group_number, telegram_id),
            )

    async def set_timezone(self, telegram_id: int, timezone: str) -> None:
        async with self._db.transaction() as conn:
            await conn.execute(
                f"UPDATE users SET timezone = ?, updated_at = {_NOW} WHERE telegram_id = ?",
                (timezone, telegram_id),
            )
