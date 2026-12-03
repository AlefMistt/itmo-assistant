"""Репозиторий настроек пользователя (таблица user_settings)."""
from __future__ import annotations

import json
import logging
from collections.abc import Iterable

from database.database import Database
from database.models import DEFAULT_OFFSETS, UserSettings

logger = logging.getLogger(__name__)


def _parse_offsets(raw: str) -> tuple[int, ...]:
    try:
        values = json.loads(raw)
        offsets = sorted({int(v) for v in values if int(v) > 0}, reverse=True)
    except (ValueError, TypeError):
        logger.warning("Повреждённые настройки интервалов, использую значения по умолчанию")
        return DEFAULT_OFFSETS
    return tuple(offsets)


class SettingsRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def get(self, user_id: int) -> UserSettings:
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "SELECT reminder_offsets_minutes, reminders_enabled "
                "FROM user_settings WHERE user_id = ?",
                (user_id,),
            )
            row = await cursor.fetchone()
        if row is None:
            return UserSettings(offsets_minutes=DEFAULT_OFFSETS, reminders_enabled=True)
        return UserSettings(
            offsets_minutes=_parse_offsets(row["reminder_offsets_minutes"]),
            reminders_enabled=bool(row["reminders_enabled"]),
        )

    async def set_offsets(self, user_id: int, offsets: Iterable[int]) -> None:
        value = json.dumps(sorted(set(offsets), reverse=True))
        async with self._db.transaction() as conn:
            await conn.execute("INSERT OR IGNORE INTO user_settings (user_id) VALUES (?)", (user_id,))
            await conn.execute(
                "UPDATE user_settings SET reminder_offsets_minutes = ? WHERE user_id = ?",
                (value, user_id),
            )

    async def set_enabled(self, user_id: int, enabled: bool) -> None:
        async with self._db.transaction() as conn:
            await conn.execute("INSERT OR IGNORE INTO user_settings (user_id) VALUES (?)", (user_id,))
            await conn.execute(
                "UPDATE user_settings SET reminders_enabled = ? WHERE user_id = ?",
                (int(enabled), user_id),
            )
