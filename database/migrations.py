"""Миграции схемы БД.

Версия схемы хранится в SQLite в PRAGMA user_version. Чтобы изменить схему,
добавьте новую запись в конец MIGRATIONS (старые записи НЕ редактируйте):
при запуске применятся только те миграции, которых в базе ещё нет.
"""
from __future__ import annotations

import logging

import aiosqlite

logger = logging.getLogger(__name__)

MIGRATIONS: list[tuple[int, str]] = [
    (
        1,
        """
        CREATE TABLE users (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER NOT NULL UNIQUE,
            username    TEXT,
            first_name  TEXT,
            group_number TEXT,
            timezone    TEXT NOT NULL DEFAULT 'Europe/Moscow',
            created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );

        -- Настройки отдельной таблицей 1:1, чтобы users не разрастался.
        -- reminder_offsets_minutes: JSON-список «за сколько минут напоминать»
        -- (10080 = 7 дней, 4320 = 3 дня, 1440 = 1 день, 120 = 2 часа).
        CREATE TABLE user_settings (
            user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            reminder_offsets_minutes TEXT NOT NULL DEFAULT '[10080,4320,1440,120]',
            reminders_enabled INTEGER NOT NULL DEFAULT 1
        );
        """,
    ),
    (
        2,
        """
        -- Задание (общая часть). Не зависит от того, кто и как его выполняет.
        CREATE TABLE deadlines (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            owner_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            -- NULL = личное задание. Для общих заданий группы позже здесь будет
            -- id учебной группы (внешний ключ добавим миграцией вместе с таблицей групп).
            group_id    INTEGER,
            subject     TEXT NOT NULL,
            title       TEXT NOT NULL,
            description TEXT,
            due_at      TEXT NOT NULL,              -- UTC, ISO 8601
            url         TEXT,
            priority    INTEGER NOT NULL DEFAULT 2 CHECK (priority BETWEEN 1 AND 3),
            created_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now')),
            updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        CREATE INDEX idx_deadlines_owner ON deadlines(owner_id);
        CREATE INDEX idx_deadlines_due ON deadlines(due_at);

        -- Индивидуальный статус: «кто видит задание и выполнил ли он его».
        -- Для личного задания — одна строка (владелец). Для общего задания
        -- появится по строке на каждого участника группы.
        CREATE TABLE deadline_statuses (
            deadline_id  INTEGER NOT NULL REFERENCES deadlines(id) ON DELETE CASCADE,
            user_id      INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            status       TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'done')),
            completed_at TEXT,
            PRIMARY KEY (deadline_id, user_id)
        );
        CREATE INDEX idx_statuses_user ON deadline_statuses(user_id, status);
        """,
    ),
    (
        3,
        """
        -- Напоминания можно выключить для конкретного задания, и это личное
        -- решение пользователя (поэтому колонка в статусах, а не в deadlines).
        ALTER TABLE deadline_statuses
            ADD COLUMN reminders_enabled INTEGER NOT NULL DEFAULT 1;

        -- Одна строка = одно запланированное уведомление одного пользователя.
        CREATE TABLE reminders (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            deadline_id     INTEGER NOT NULL REFERENCES deadlines(id) ON DELETE CASCADE,
            user_id         INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            -- 'offset' — по расписанию («за N минут до срока»),
            -- 'snooze' — разовое «напомнить позже» (offset_minutes = 0)
            kind            TEXT NOT NULL DEFAULT 'offset' CHECK (kind IN ('offset', 'snooze')),
            offset_minutes  INTEGER NOT NULL,
            remind_at       TEXT NOT NULL,           -- UTC
            status          TEXT NOT NULL DEFAULT 'pending'
                            CHECK (status IN ('pending', 'sent', 'skipped', 'failed')),
            attempts        INTEGER NOT NULL DEFAULT 0,
            next_attempt_at TEXT,                    -- UTC, не раньше этого момента (повтор после сбоя)
            last_error      TEXT,
            sent_at         TEXT,
            created_at      TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
        );
        -- Защита от дублей: один интервал одного задания у одного пользователя — одна строка.
        -- Благодаря ей уже отправленное напоминание не создаётся повторно при пересчётах.
        CREATE UNIQUE INDEX uq_reminders_offset
            ON reminders(deadline_id, user_id, offset_minutes) WHERE kind = 'offset';
        CREATE INDEX idx_reminders_pending ON reminders(status, remind_at);
        CREATE INDEX idx_reminders_user ON reminders(user_id, deadline_id);
        """,
    ),
]


async def run_migrations(conn: aiosqlite.Connection) -> None:
    cursor = await conn.execute("PRAGMA user_version")
    row = await cursor.fetchone()
    current = int(row[0]) if row else 0

    for version, script in MIGRATIONS:
        if version <= current:
            continue
        logger.info("Применяю миграцию БД v%d", version)
        # executescript сам управляет транзакцией, поэтому BEGIN/COMMIT пишем явно:
        # либо применяется всё, либо ничего.
        await conn.executescript(
            f"BEGIN;\n{script}\nPRAGMA user_version = {version};\nCOMMIT;"
        )
