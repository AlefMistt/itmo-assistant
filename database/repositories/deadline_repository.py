"""Репозиторий заданий: весь SQL про deadlines / deadline_statuses живёт здесь.

Запросы на чтение всегда идут через deadline_statuses с условием user_id = ?:
пользователь физически не может получить задание, к которому у него нет доступа.
"""
from __future__ import annotations

from datetime import datetime

import aiosqlite

from database.database import Database
from database.models import STATUS_ACTIVE, STATUS_DONE, Deadline
from utils.datetime_utils import from_db, to_db

# Белый список колонок: имя колонки подставляется в SQL строкой, поэтому
# берём его только из этого набора, а значения — всегда через параметры (?).
EDITABLE_COLUMNS = frozenset({"subject", "title", "description", "due_at", "url", "priority"})

_NOW = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
_SELECT = """
    SELECT d.id, d.owner_id, d.group_id, d.subject, d.title, d.description,
           d.due_at, d.url, d.priority, s.status, s.completed_at, s.reminders_enabled
    FROM deadlines d
    JOIN deadline_statuses s ON s.deadline_id = d.id
"""


def _row_to_deadline(row: aiosqlite.Row) -> Deadline:
    return Deadline(
        id=row["id"],
        owner_id=row["owner_id"],
        group_id=row["group_id"],
        subject=row["subject"],
        title=row["title"],
        description=row["description"],
        due_at=from_db(row["due_at"]),
        url=row["url"],
        priority=row["priority"],
        status=row["status"],
        completed_at=from_db(row["completed_at"]) if row["completed_at"] else None,
        reminders_enabled=bool(row["reminders_enabled"]),
    )


class DeadlineRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def create(
        self,
        owner_id: int,
        subject: str,
        title: str,
        description: str | None,
        due_at: datetime,
        url: str | None,
        priority: int,
    ) -> int:
        """Создаёт личное задание и статус владельца в одной транзакции."""
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "INSERT INTO deadlines (owner_id, subject, title, description, due_at, url, priority) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (owner_id, subject, title, description, to_db(due_at), url, priority),
            )
            deadline_id = cursor.lastrowid
            assert deadline_id is not None
            await conn.execute(
                "INSERT INTO deadline_statuses (deadline_id, user_id) VALUES (?, ?)",
                (deadline_id, owner_id),
            )
        return deadline_id

    async def get_for_user(self, user_id: int, deadline_id: int) -> Deadline | None:
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                f"{_SELECT} WHERE d.id = ? AND s.user_id = ?", (deadline_id, user_id)
            )
            row = await cursor.fetchone()
        return _row_to_deadline(row) if row else None

    async def list_for_user(
        self, user_id: int, status: str, limit: int, offset: int
    ) -> list[Deadline]:
        # Активные — по ближайшему сроку; выполненные — недавно выполненные сверху.
        order = (
            "s.completed_at DESC, d.id DESC"
            if status == STATUS_DONE
            else "d.due_at ASC, d.id ASC"
        )
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                f"{_SELECT} WHERE s.user_id = ? AND s.status = ? "
                f"ORDER BY {order} LIMIT ? OFFSET ?",
                (user_id, status, limit, offset),
            )
            rows = await cursor.fetchall()
        return [_row_to_deadline(row) for row in rows]

    async def count_for_user(self, user_id: int, status: str) -> int:
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "SELECT COUNT(*) FROM deadline_statuses WHERE user_id = ? AND status = ?",
                (user_id, status),
            )
            row = await cursor.fetchone()
        return int(row[0]) if row else 0

    async def recent_subjects(self, user_id: int, limit: int) -> list[str]:
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "SELECT d.subject FROM deadlines d "
                "JOIN deadline_statuses s ON s.deadline_id = d.id "
                "WHERE s.user_id = ? GROUP BY d.subject "
                "ORDER BY MAX(d.id) DESC LIMIT ?",
                (user_id, limit),
            )
            rows = await cursor.fetchall()
        return [row["subject"] for row in rows]

    async def update_field(
        self, deadline_id: int, owner_id: int, column: str, value: str | int | None
    ) -> bool:
        """Меняет одно поле. True, если строка найдена и принадлежит owner_id."""
        if column not in EDITABLE_COLUMNS:
            raise ValueError(f"Поле {column!r} нельзя редактировать")
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                f"UPDATE deadlines SET {column} = ?, updated_at = {_NOW} "
                "WHERE id = ? AND owner_id = ?",
                (value, deadline_id, owner_id),
            )
            return cursor.rowcount > 0

    async def delete(self, deadline_id: int, owner_id: int) -> bool:
        """Удаляет задание; статусы (и позже напоминания) удаляются каскадом."""
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "DELETE FROM deadlines WHERE id = ? AND owner_id = ?",
                (deadline_id, owner_id),
            )
            return cursor.rowcount > 0

    async def set_status(
        self, user_id: int, deadline_id: int, status: str, completed_at: datetime | None
    ) -> bool:
        """Меняет статус пользователя. False, если статус уже такой (повторное нажатие)
        или у пользователя нет этого задания."""
        if status not in (STATUS_ACTIVE, STATUS_DONE):
            raise ValueError(status)
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "UPDATE deadline_statuses SET status = ?, completed_at = ? "
                "WHERE deadline_id = ? AND user_id = ? AND status != ?",
                (status, to_db(completed_at) if completed_at else None,
                 deadline_id, user_id, status),
            )
            return cursor.rowcount > 0

    async def set_reminders_enabled(self, user_id: int, deadline_id: int, enabled: bool) -> bool:
        """Личный выключатель напоминаний. False, если значение уже такое или задания нет."""
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "UPDATE deadline_statuses SET reminders_enabled = ? "
                "WHERE deadline_id = ? AND user_id = ? AND reminders_enabled != ?",
                (int(enabled), deadline_id, user_id, int(enabled)),
            )
            return cursor.rowcount > 0
