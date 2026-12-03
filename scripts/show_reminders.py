"""Диагностика: показывает запланированные и отправленные напоминания из БД.

Запуск (бот можно не останавливать, скрипт только читает):
    python scripts/show_reminders.py
Время выводится в UTC. Токен и персональные данные скрипт не читает и не печатает.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def main() -> int:
    db_path = Path(os.getenv("DATABASE_PATH", "data/itmo_assistant.db"))
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path
    if not db_path.exists():
        print("Файл базы данных не найден:", db_path.name)
        return 1
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    rows = conn.execute(
        """
        SELECT r.id, d.subject, d.title, d.due_at, r.kind, r.offset_minutes,
               r.remind_at, r.status, r.attempts, COALESCE(r.last_error, '')
        FROM reminders r JOIN deadlines d ON d.id = r.deadline_id
        ORDER BY r.remind_at, r.id
        """
    ).fetchall()
    print(f"Напоминаний в базе: {len(rows)}\n")
    header = ("id", "предмет", "задание", "срок (UTC)", "тип", "за, мин", "когда (UTC)", "статус", "попыт.", "ошибка")
    print(" | ".join(header))
    for row in rows:
        print(" | ".join(str(x) for x in row))
    return 0


if __name__ == "__main__":
    sys.exit(main())
