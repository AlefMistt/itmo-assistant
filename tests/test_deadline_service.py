import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from database.database import Database
from database.models import STATUS_ACTIVE, STATUS_DONE
from database.repositories.deadline_repository import DeadlineRepository
from database.repositories.user_repository import UserRepository
from services.deadline_service import (
    DeadlineNotFoundError,
    DeadlineService,
    DeadlineValidationError,
)

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def run_scenario(tmp_path, scenario):
    """Поднимает чистую БД, двух пользователей и сервис; запускает async-сценарий."""
    async def runner():
        db = Database(tmp_path / "test.db")
        await db.connect()
        users = UserRepository(db)
        alice, _ = await users.upsert(1, "alice", "Alice")
        bob, _ = await users.upsert(2, "bob", "Bob")
        service = DeadlineService(DeadlineRepository(db), clock=lambda: NOW)
        try:
            await scenario(service, alice, bob, db)
        finally:
            await db.close()
    asyncio.run(runner())


async def add(service, user, title, delta, subject="Программирование", **kw):
    return await service.create(
        user, subject=subject, title=title, description=kw.get("description"),
        due_at=NOW + delta, url=kw.get("url"), priority=kw.get("priority", 2),
    )


def test_create_and_sorted_by_due(tmp_path):
    async def scenario(service, alice, bob, db):
        await add(service, alice, "поздно", timedelta(days=6))
        await add(service, alice, "скоро", timedelta(hours=8))
        await add(service, alice, "средне", timedelta(days=2))
        page = await service.list_page(alice, STATUS_ACTIVE, 0, 10)
        assert [d.title for d in page.items] == ["скоро", "средне", "поздно"]
        assert page.total == 3 and page.pages == 1
        assert all(d.owner_id == alice.id and d.group_id is None for d in page.items)
    run_scenario(tmp_path, scenario)


def test_pagination_clamps_page(tmp_path):
    async def scenario(service, alice, bob, db):
        for i in range(7):
            await add(service, alice, f"t{i}", timedelta(days=i + 1))
        p0 = await service.list_page(alice, STATUS_ACTIVE, 0, 5)
        p1 = await service.list_page(alice, STATUS_ACTIVE, 1, 5)
        p9 = await service.list_page(alice, STATUS_ACTIVE, 9, 5)   # устаревший номер
        assert (len(p0.items), len(p1.items), p0.pages) == (5, 2, 2)
        assert p9.page == 1 and [d.title for d in p9.items] == ["t5", "t6"]
        empty = await service.list_page(bob, STATUS_ACTIVE, 3, 5)
        assert empty.items == [] and empty.page == 0 and empty.pages == 1
    run_scenario(tmp_path, scenario)


def test_done_and_undo_are_idempotent(tmp_path):
    async def scenario(service, alice, bob, db):
        d = await add(service, alice, "лаба", timedelta(days=1))
        assert await service.set_done(alice, d.id, True) is True
        assert await service.set_done(alice, d.id, True) is False      # повторное нажатие
        done = await service.get(alice, d.id)
        assert done.is_done and done.completed_at == NOW
        assert (await service.list_page(alice, STATUS_ACTIVE, 0, 5)).total == 0
        assert (await service.list_page(alice, STATUS_DONE, 0, 5)).total == 1
        assert await service.set_done(alice, d.id, False) is True
        back = await service.get(alice, d.id)
        assert not back.is_done and back.completed_at is None
    run_scenario(tmp_path, scenario)


def test_update_fields(tmp_path):
    async def scenario(service, alice, bob, db):
        d = await add(service, alice, "лаба", timedelta(days=1))
        d = await service.update_field(alice, d.id, "title", "  новая   лаба ")
        assert d.title == "новая лаба"
        d = await service.update_field(alice, d.id, "description", "текст")
        assert d.description == "текст"
        d = await service.update_field(alice, d.id, "description", None)   # «Убрать»
        assert d.description is None
        d = await service.update_field(alice, d.id, "url", "github.com/x/y")
        assert d.url == "https://github.com/x/y"
        d = await service.update_field(alice, d.id, "priority", 1)
        assert d.priority == 1
        # дата вводится в часовом поясе пользователя (Москва, UTC+3)
        d = await service.update_field(alice, d.id, "due_at", "10.12.2026 18:00")
        assert d.due_at == datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)
    run_scenario(tmp_path, scenario)


def test_validation_errors(tmp_path):
    async def scenario(service, alice, bob, db):
        d = await add(service, alice, "лаба", timedelta(days=1))
        with pytest.raises(DeadlineValidationError):
            await service.update_field(alice, d.id, "title", "   ")
        with pytest.raises(DeadlineValidationError):
            await service.update_field(alice, d.id, "title", "x" * 201)
        with pytest.raises(DeadlineValidationError):
            await service.update_field(alice, d.id, "url", "not a link")
        with pytest.raises(DeadlineValidationError):
            await service.update_field(alice, d.id, "url", "ftp://a.ru/x")
        with pytest.raises(DeadlineValidationError):
            await service.update_field(alice, d.id, "due_at", "01.12.2026")  # в прошлом
        with pytest.raises(DeadlineValidationError):
            await service.update_field(alice, d.id, "due_at", "когда-нибудь")
        with pytest.raises(DeadlineValidationError):
            await service.update_field(alice, d.id, "priority", 7)
        with pytest.raises(ValueError):
            await service.update_field(alice, d.id, "owner_id", 2)   # чужое поле
        with pytest.raises(DeadlineValidationError):
            await add(service, alice, "прошлое", timedelta(hours=-1))
        # после всех ошибок задание не изменилось
        same = await service.get(alice, d.id)
        assert same.title == "лаба" and same.url is None
    run_scenario(tmp_path, scenario)


def test_user_cannot_touch_foreign_deadline(tmp_path):
    async def scenario(service, alice, bob, db):
        d = await add(service, alice, "личное", timedelta(days=1))
        assert await service.get(bob, d.id) is None
        assert (await service.list_page(bob, STATUS_ACTIVE, 0, 5)).total == 0
        assert await service.set_done(bob, d.id, True) is False
        assert await service.delete(bob, d.id) is False
        with pytest.raises(DeadlineNotFoundError):
            await service.update_field(bob, d.id, "title", "взлом")
        mine = await service.get(alice, d.id)
        assert mine.title == "личное" and not mine.is_done
    run_scenario(tmp_path, scenario)


def test_delete_cascades_statuses(tmp_path):
    async def scenario(service, alice, bob, db):
        d = await add(service, alice, "лаба", timedelta(days=1))
        assert await service.delete(alice, d.id) is True
        assert await service.delete(alice, d.id) is False              # повторное нажатие
        assert await service.get(alice, d.id) is None
        async with db.transaction() as conn:
            cur = await conn.execute("SELECT COUNT(*) FROM deadline_statuses")
            assert (await cur.fetchone())[0] == 0
    run_scenario(tmp_path, scenario)


def test_recent_subjects_and_quick_due(tmp_path):
    async def scenario(service, alice, bob, db):
        await add(service, alice, "a", timedelta(days=1), subject="Алгоритмы")
        await add(service, alice, "b", timedelta(days=1), subject="Матан")
        await add(service, alice, "c", timedelta(days=1), subject="Алгоритмы")
        assert await service.recent_subjects(alice) == ["Алгоритмы", "Матан"]
        assert await service.recent_subjects(bob) == []
        # «сегодня 23:59» по Москве = 20:59 UTC
        assert service.due_in_days("Europe/Moscow", 0) == datetime(2026, 12, 3, 20, 59, tzinfo=timezone.utc)
    run_scenario(tmp_path, scenario)
