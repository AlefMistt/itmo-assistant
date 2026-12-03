import asyncio
import sqlite3

from database.database import Database
from database.migrations import MIGRATIONS


def test_upgrade_from_v2_keeps_data_and_adds_reminders(tmp_path):
    path = tmp_path / "old.db"
    # Создаём базу ровно в состоянии «после этапа 2» (миграции 1 и 2) и наполняем её.
    conn = sqlite3.connect(path)
    for version, script in MIGRATIONS:
        if version <= 2:
            conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {version};\nCOMMIT;")
    conn.execute("INSERT INTO users (telegram_id, group_number) VALUES (1, 'X0000')")
    conn.execute("INSERT INTO user_settings (user_id) VALUES (1)")
    conn.execute("INSERT INTO deadlines (owner_id, subject, title, due_at) "
                 "VALUES (1, 'Прога', 'старое', '2027-01-01T10:00:00Z')")
    conn.execute("INSERT INTO deadline_statuses (deadline_id, user_id, status) VALUES (1, 1, 'done')")
    conn.commit()
    conn.close()

    async def scenario():
        db = Database(path)
        await db.connect()                     # применяется только миграция 3
        async with db.transaction() as c:
            cur = await c.execute("PRAGMA user_version")
            assert (await cur.fetchone())[0] == max(v for v, _ in MIGRATIONS)
            cur = await c.execute("SELECT title FROM deadlines")
            assert (await cur.fetchone())["title"] == "старое"
            cur = await c.execute("SELECT status, reminders_enabled FROM deadline_statuses")
            row = await cur.fetchone()
            assert (row["status"], row["reminders_enabled"]) == ("done", 1)   # старые данные целы
            cur = await c.execute("SELECT COUNT(*) FROM reminders")
            assert (await cur.fetchone())[0] == 0
        await db.close()
        db = Database(path)                    # повторный запуск: миграции не применяются заново
        await db.connect()
        await db.close()

    asyncio.run(scenario())


def test_reminder_unique_slot(tmp_path):
    async def scenario():
        db = Database(tmp_path / "u.db")
        await db.connect()
        async with db.transaction() as c:
            await c.execute("INSERT INTO users (telegram_id) VALUES (1)")
            await c.execute("INSERT INTO deadlines (owner_id, subject, title, due_at) "
                            "VALUES (1, 'a', 'b', '2027-01-01T10:00:00Z')")
            for _ in range(2):
                await c.execute("INSERT OR IGNORE INTO reminders (deadline_id, user_id, kind, "
                                "offset_minutes, remind_at) VALUES (1, 1, 'offset', 120, '2027-01-01T08:00:00Z')")
            cur = await c.execute("SELECT COUNT(*) FROM reminders")
            assert (await cur.fetchone())[0] == 1
        await db.close()
    asyncio.run(scenario())
