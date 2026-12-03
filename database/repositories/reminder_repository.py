"""Репозиторий напоминаний: весь SQL про таблицу reminders."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

import aiosqlite

from database.database import Database
from database.models import (
    KIND_OFFSET,
    KIND_SNOOZE,
    STATUS_ACTIVE,
    Deadline,
    DueReminder,
    Participation,
    ReminderRow,
)
from utils.datetime_utils import from_db, to_db


class ReminderRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    # ---------- планирование ----------

    async def replace_offsets(
        self,
        deadline_id: int,
        user_id: int,
        now: datetime,
        items: Sequence[tuple[int, datetime]],
    ) -> None:
        """Атомарно пересоздаёт ПЛАНОВЫЕ напоминания пары (задание, пользователь).

        Удаляются только будущие ещё не отправленные напоминания. Просроченные
        pending-записи (бот был выключен) не трогаем — их разберёт диспетчер.
        Новые вставляются через INSERT OR IGNORE: если такой интервал уже есть
        (например, уже отправлен), дубликат не появится.
        """
        async with self._db.transaction() as conn:
            await conn.execute(
                "DELETE FROM reminders WHERE deadline_id = ? AND user_id = ? "
                "AND kind = ? AND status = 'pending' AND remind_at > ?",
                (deadline_id, user_id, KIND_OFFSET, to_db(now)),
            )
            for offset, remind_at in items:
                await conn.execute(
                    "INSERT OR IGNORE INTO reminders "
                    "(deadline_id, user_id, kind, offset_minutes, remind_at) VALUES (?, ?, ?, ?, ?)",
                    (deadline_id, user_id, KIND_OFFSET, offset, to_db(remind_at)),
                )

    async def replace_snooze(self, deadline_id: int, user_id: int, remind_at: datetime) -> None:
        """Одно активное «напомнить позже» на пару (задание, пользователь)."""
        async with self._db.transaction() as conn:
            await conn.execute(
                "DELETE FROM reminders WHERE deadline_id = ? AND user_id = ? "
                "AND kind = ? AND status = 'pending'",
                (deadline_id, user_id, KIND_SNOOZE),
            )
            await conn.execute(
                "INSERT INTO reminders (deadline_id, user_id, kind, offset_minutes, remind_at) "
                "VALUES (?, ?, ?, 0, ?)",
                (deadline_id, user_id, KIND_SNOOZE, to_db(remind_at)),
            )

    async def cancel_pending(self, deadline_id: int, user_id: int | None = None) -> None:
        """Отменяет все неотправленные напоминания (выполнено / выключено)."""
        sql = "DELETE FROM reminders WHERE deadline_id = ? AND status = 'pending'"
        params: list[int] = [deadline_id]
        if user_id is not None:
            sql += " AND user_id = ?"
            params.append(user_id)
        async with self._db.transaction() as conn:
            await conn.execute(sql, params)

    async def delete_all_for_deadline(self, deadline_id: int) -> None:
        """Полный сброс при смене срока: история отправок относится к старому сроку."""
        async with self._db.transaction() as conn:
            await conn.execute("DELETE FROM reminders WHERE deadline_id = ?", (deadline_id,))

    async def active_participations(
        self, user_id: int | None = None, deadline_id: int | None = None
    ) -> list[Participation]:
        """Активные задания с включёнными напоминаниями (фильтры необязательны)."""
        sql = (
            "SELECT s.user_id, s.deadline_id, d.due_at FROM deadline_statuses s "
            "JOIN deadlines d ON d.id = s.deadline_id "
            "WHERE s.status = ? AND s.reminders_enabled = 1"
        )
        params: list[object] = [STATUS_ACTIVE]
        if user_id is not None:
            sql += " AND s.user_id = ?"
            params.append(user_id)
        if deadline_id is not None:
            sql += " AND s.deadline_id = ?"
            params.append(deadline_id)
        async with self._db.transaction() as conn:
            cursor = await conn.execute(sql, params)
            rows = await cursor.fetchall()
        return [Participation(r["user_id"], r["deadline_id"], from_db(r["due_at"])) for r in rows]

    # ---------- отправка ----------

    async def due_batch(self, now: datetime, limit: int) -> list[DueReminder]:
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                """
                SELECT r.id AS reminder_id, r.deadline_id, r.user_id, r.kind, r.offset_minutes,
                       r.remind_at, r.attempts, r.next_attempt_at,
                       d.owner_id, d.group_id, d.subject, d.title, d.description, d.due_at,
                       d.url, d.priority,
                       s.status, s.completed_at, s.reminders_enabled AS task_enabled,
                       u.telegram_id, u.timezone, us.reminders_enabled AS user_enabled
                FROM reminders r
                JOIN deadlines d ON d.id = r.deadline_id
                JOIN deadline_statuses s ON s.deadline_id = r.deadline_id AND s.user_id = r.user_id
                JOIN users u ON u.id = r.user_id
                LEFT JOIN user_settings us ON us.user_id = r.user_id
                WHERE r.status = 'pending' AND r.remind_at <= ?
                ORDER BY r.remind_at ASC, r.id ASC
                LIMIT ?
                """,
                (to_db(now), limit),
            )
            rows = await cursor.fetchall()
        return [_row_to_due(row) for row in rows]

    async def mark_sent(self, reminder_id: int, now: datetime) -> None:
        async with self._db.transaction() as conn:
            await conn.execute(
                "UPDATE reminders SET status = 'sent', sent_at = ?, last_error = NULL WHERE id = ?",
                (to_db(now), reminder_id),
            )

    async def mark_skipped(self, reminder_ids: Sequence[int]) -> None:
        if not reminder_ids:
            return
        placeholders = ",".join("?" * len(reminder_ids))   # только знаки «?», значения — параметрами
        async with self._db.transaction() as conn:
            await conn.execute(
                f"UPDATE reminders SET status = 'skipped' WHERE id IN ({placeholders})",
                list(reminder_ids),
            )

    async def mark_failed(self, reminder_id: int, error: str) -> None:
        async with self._db.transaction() as conn:
            await conn.execute(
                "UPDATE reminders SET status = 'failed', last_error = ? WHERE id = ?",
                (error[:300], reminder_id),
            )

    async def schedule_retry(
        self, reminder_id: int, attempts: int, next_attempt_at: datetime, error: str
    ) -> None:
        async with self._db.transaction() as conn:
            await conn.execute(
                "UPDATE reminders SET attempts = ?, next_attempt_at = ?, last_error = ? WHERE id = ?",
                (attempts, to_db(next_attempt_at), error[:300], reminder_id),
            )

    # ---------- чтение (карточка, тесты, диагностика) ----------

    async def list_for(self, deadline_id: int, user_id: int) -> list[ReminderRow]:
        async with self._db.transaction() as conn:
            cursor = await conn.execute(
                "SELECT id, deadline_id, user_id, kind, offset_minutes, remind_at, status, attempts "
                "FROM reminders WHERE deadline_id = ? AND user_id = ? ORDER BY remind_at, id",
                (deadline_id, user_id),
            )
            rows = await cursor.fetchall()
        return [
            ReminderRow(
                r["id"], r["deadline_id"], r["user_id"], r["kind"], r["offset_minutes"],
                from_db(r["remind_at"]), r["status"], r["attempts"],
            )
            for r in rows
        ]


def _row_to_due(row: aiosqlite.Row) -> DueReminder:
    deadline = Deadline(
        id=row["deadline_id"],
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
        reminders_enabled=bool(row["task_enabled"]),
    )
    return DueReminder(
        reminder_id=row["reminder_id"],
        deadline_id=row["deadline_id"],
        user_id=row["user_id"],
        kind=row["kind"],
        offset_minutes=row["offset_minutes"],
        remind_at=from_db(row["remind_at"]),
        attempts=row["attempts"],
        next_attempt_at=from_db(row["next_attempt_at"]) if row["next_attempt_at"] else None,
        deadline=deadline,
        telegram_id=row["telegram_id"],
        timezone=row["timezone"],
        user_enabled=True if row["user_enabled"] is None else bool(row["user_enabled"]),
    )
