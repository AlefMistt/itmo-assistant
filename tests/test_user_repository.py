import asyncio

from database.database import Database
from database.repositories.user_repository import UserRepository


def test_upsert_and_update(tmp_path):
    async def scenario():
        db = Database(tmp_path / "t.db")
        await db.connect()
        repo = UserRepository(db)

        user, is_new = await repo.upsert(42, "vasya", "Вася")
        assert is_new and user.timezone == "Europe/Moscow" and user.group_number is None

        user, is_new = await repo.upsert(42, "vasya2", "Вася")
        assert not is_new and user.username == "vasya2"

        await repo.set_group(42, "M3100")
        await repo.set_timezone(42, "Europe/Athens")
        user = await repo.get_by_telegram_id(42)
        assert user.group_number == "M3100" and user.timezone == "Europe/Athens"
        assert await repo.get_by_telegram_id(999) is None
        await db.close()

    asyncio.run(scenario())
