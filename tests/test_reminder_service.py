import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from database.database import Database
from database.models import DEFAULT_OFFSETS
from database.repositories.deadline_repository import DeadlineRepository
from database.repositories.reminder_repository import ReminderRepository
from database.repositories.settings_repository import SettingsRepository
from database.repositories.user_repository import UserRepository
from services.deadline_service import DeadlineService
from services.notifier import PermanentSendError, TransientSendError
from services.reminder_service import MAX_ATTEMPTS, ReminderError, ReminderService

T0 = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, **kw):
        self.now += timedelta(**kw)


class FakeNotifier:
    """Записывает отправки; можно заставить падать для выбранных telegram_id."""

    def __init__(self):
        self.sent = []          # (telegram_id, deadline_id, remaining)
        self.errors = {}        # telegram_id -> исключение, которое нужно бросить

    async def send_reminder(self, n):
        err = self.errors.get(n.telegram_id)
        if err is not None:
            raise err
        self.sent.append((n.telegram_id, n.deadline.id, n.deadline.due_at - n.now))


class Env:
    pass


def run(tmp_path, scenario):
    async def runner():
        db = Database(tmp_path / "t.db")
        await db.connect()
        env = Env()
        env.db, env.clock, env.notifier = db, Clock(T0), FakeNotifier()
        env.rrepo = ReminderRepository(db)
        env.srepo = SettingsRepository(db)
        env.drepo = DeadlineRepository(db)
        users = UserRepository(db)
        env.alice, _ = await users.upsert(1, "alice", "Alice")
        env.bob, _ = await users.upsert(2, "bob", "Bob")
        env.reminders = ReminderService(
            env.rrepo, env.srepo, env.drepo, env.notifier, clock=env.clock, send_delay=0
        )
        env.deadlines = DeadlineService(env.drepo, clock=env.clock, reminders=env.reminders)
        try:
            await scenario(env)
        finally:
            await db.close()
    asyncio.run(runner())


async def add(env, user, delta, title="лаба"):
    return await env.deadlines.create(
        user, subject="Прога", title=title, description=None,
        due_at=env.clock.now + delta, url=None, priority=2,
    )


async def pending(env, user, deadline):
    rows = await env.rrepo.list_for(deadline.id, user.id)
    return [r for r in rows if r.status == "pending"]


def test_default_offsets_planned(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(days=10))
        rows = await pending(env, env.alice, d)
        assert sorted(r.offset_minutes for r in rows) == sorted(DEFAULT_OFFSETS)
        by = {r.offset_minutes: r.remind_at for r in rows}
        assert by[120] == d.due_at - timedelta(hours=2)
        assert by[10080] == d.due_at - timedelta(days=7)
    run(tmp_path, sc)


def test_past_offsets_not_planned(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(hours=5))
        rows = await pending(env, env.alice, d)
        assert [r.offset_minutes for r in rows] == [120]
    run(tmp_path, sc)


def test_send_once_and_no_resend(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(hours=5))   # напоминание за 2 ч = через 3 ч
        assert (await env.reminders.dispatch_due()).sent == 0
        env.clock.advance(hours=3, minutes=1)
        stats = await env.reminders.dispatch_due()
        assert stats.sent == 1 and len(env.notifier.sent) == 1
        # повторные проходы ничего не шлют
        assert (await env.reminders.dispatch_due()).sent == 0
        assert len(env.notifier.sent) == 1
    run(tmp_path, sc)


def test_restart_does_not_duplicate_or_resend(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(hours=5))
        env.clock.advance(hours=3, minutes=1)
        await env.reminders.dispatch_due()
        assert len(env.notifier.sent) == 1
        before = await env.rrepo.list_for(d.id, env.alice.id)
        # «перезапуск»: новый экземпляр сервиса + сверка при старте
        fresh = ReminderService(env.rrepo, env.srepo, env.drepo, env.notifier,
                                clock=env.clock, send_delay=0)
        await fresh.reconcile()
        await fresh.reconcile()
        after = await env.rrepo.list_for(d.id, env.alice.id)
        assert [(r.id, r.status) for r in before] == [(r.id, r.status) for r in after]
        assert (await fresh.dispatch_due()).sent == 0
        assert len(env.notifier.sent) == 1
    run(tmp_path, sc)


def test_missed_reminders_send_only_latest(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(days=10))      # 4 напоминания
        env.clock.advance(days=9, hours=2)                       # бот «спал»: до срока 22 ч
        stats = await env.reminders.dispatch_due()
        # созрели 7д, 3д, 1д; шлём только самое свежее (за 1 день), остальные пропущены
        assert stats.sent == 1 and stats.skipped == 2
        (_, _, remaining) = env.notifier.sent[0]
        assert remaining == timedelta(hours=22)                  # реальный остаток, не «1 день»
        rows = await env.rrepo.list_for(d.id, env.alice.id)
        assert sorted(r.status for r in rows) == ["pending", "sent", "skipped", "skipped"]
    run(tmp_path, sc)


def test_passed_deadline_is_skipped(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(hours=5))
        env.clock.advance(days=2)
        stats = await env.reminders.dispatch_due()
        assert stats.sent == 0 and stats.skipped == 1 and env.notifier.sent == []
    run(tmp_path, sc)


def test_done_cancels_and_undo_restores(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(days=10))
        assert await env.deadlines.set_done(env.alice, d.id, True)
        assert await pending(env, env.alice, d) == []
        assert await env.deadlines.set_done(env.alice, d.id, False)
        assert len(await pending(env, env.alice, d)) == 4
    run(tmp_path, sc)


def test_delete_removes_reminders(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(days=10))
        assert await env.deadlines.delete(env.alice, d.id)
        assert await env.rrepo.list_for(d.id, env.alice.id) == []
        env.clock.advance(days=9)
        assert (await env.reminders.dispatch_due()).sent == 0
    run(tmp_path, sc)


def test_due_change_recomputes(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(days=10))
        env.clock.advance(days=8)                      # 7-дневное и 3-дневное: 7д созрело
        await env.reminders.dispatch_due()             # уходит напоминание за 3 дня? нет — за 7 дней
        sent_before = len(env.notifier.sent)
        updated = await env.deadlines.update_field(env.alice, d.id, "due_at", "20.12.2026 12:00")
        rows = await env.rrepo.list_for(d.id, env.alice.id)
        assert all(r.remind_at <= updated.due_at for r in rows)
        # старая история отправок сброшена, интервалы пересчитаны от нового срока
        assert {r.offset_minutes for r in rows if r.status == "pending"} == {10080, 4320, 1440, 120} - {
            r.offset_minutes for r in rows if r.status != "pending"}
        for r in rows:
            assert r.remind_at == updated.due_at - timedelta(minutes=r.offset_minutes)
        assert sent_before == 1
    run(tmp_path, sc)


def test_task_mute_and_unmute(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(days=10))
        assert await env.deadlines.set_reminders_enabled(env.alice, d.id, False)
        assert not await env.deadlines.set_reminders_enabled(env.alice, d.id, False)  # уже выключено
        assert await pending(env, env.alice, d) == []
        env.clock.advance(days=9)
        assert (await env.reminders.dispatch_due()).sent == 0
        assert await env.deadlines.set_reminders_enabled(env.alice, d.id, True)
        assert len(await pending(env, env.alice, d)) >= 1
        assert (await env.deadlines.get(env.alice, d.id)).reminders_enabled
    run(tmp_path, sc)


def test_settings_change_replans_without_resending(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(days=10))
        env.clock.advance(days=3, hours=1)                    # прошло: за 7 дней -> отправлено
        await env.reminders.dispatch_due()
        assert len(env.notifier.sent) == 1
        s = await env.reminders.toggle_offset(env.alice.id, 60)       # добавили «за 1 час»
        assert 60 in s.offsets_minutes
        s = await env.reminders.toggle_offset(env.alice.id, 4320)     # убрали «за 3 дня»
        assert 4320 not in s.offsets_minutes
        rows = await env.rrepo.list_for(d.id, env.alice.id)
        pend = {r.offset_minutes for r in rows if r.status == "pending"}
        assert pend == {1440, 120, 60}
        assert [r.status for r in rows if r.offset_minutes == 10080] == ["sent"]   # не продублировано
        await env.reminders.set_enabled(env.alice.id, False)
        assert await pending(env, env.alice, d) == []
        await env.reminders.set_enabled(env.alice.id, True)
        assert {r.offset_minutes for r in await pending(env, env.alice, d)} == {1440, 120, 60}
    run(tmp_path, sc)


def test_settings_validation(tmp_path):
    async def sc(env):
        with pytest.raises(ReminderError):
            await env.reminders.toggle_offset(env.alice.id, 7)           # нет в списке
        s = await env.reminders.get_settings(env.alice.id)
        for m in s.offsets_minutes[:-1]:
            await env.reminders.toggle_offset(env.alice.id, m)
        with pytest.raises(ReminderError):                                # последний убрать нельзя
            await env.reminders.toggle_offset(env.alice.id, (await env.reminders.get_settings(env.alice.id)).offsets_minutes[0])
        s = await env.reminders.reset_offsets(env.alice.id)
        assert s.offsets_minutes == DEFAULT_OFFSETS
    run(tmp_path, sc)


def test_transient_error_retries_then_sends(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(hours=5))
        env.clock.advance(hours=3, minutes=1)
        env.notifier.errors[1] = TransientSendError("network down")
        stats = await env.reminders.dispatch_due()
        assert stats.retried == 1 and stats.sent == 0
        # до времени повтора ничего не происходит
        assert (await env.reminders.dispatch_due()).retried == 0
        env.notifier.errors.clear()
        env.clock.advance(minutes=2)
        assert (await env.reminders.dispatch_due()).sent == 1
        rows = await env.rrepo.list_for(d.id, env.alice.id)
        assert rows[0].status == "sent" and rows[0].attempts == 1
    run(tmp_path, sc)


def test_transient_error_gives_up(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(hours=5))
        env.clock.advance(hours=3, minutes=1)
        env.notifier.errors[1] = TransientSendError("network down")
        for _ in range(MAX_ATTEMPTS + 2):
            await env.reminders.dispatch_due()
            env.clock.advance(minutes=9)    # больше максимальной паузы между повторами (8 мин)
        rows = await env.rrepo.list_for(d.id, env.alice.id)
        assert rows[0].status == "failed" and env.notifier.sent == []
    run(tmp_path, sc)


def test_retry_after_does_not_count_attempt(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(hours=5))
        env.clock.advance(hours=3, minutes=1)
        env.notifier.errors[1] = TransientSendError("flood", retry_after=30)
        await env.reminders.dispatch_due()
        rows = await env.rrepo.list_for(d.id, env.alice.id)
        assert rows[0].attempts == 0 and rows[0].status == "pending"
    run(tmp_path, sc)


def test_permanent_error_fails_and_other_users_still_served(tmp_path):
    async def sc(env):
        da = await add(env, env.alice, timedelta(hours=5), "A")
        db_ = await add(env, env.bob, timedelta(hours=5), "B")
        env.clock.advance(hours=3, minutes=1)
        env.notifier.errors[1] = PermanentSendError("blocked")
        stats = await env.reminders.dispatch_due()
        assert stats.failed == 1 and stats.sent == 1
        assert [s[0] for s in env.notifier.sent] == [2]
        assert (await env.rrepo.list_for(da.id, env.alice.id))[0].status == "failed"
        # неожиданное исключение тоже не останавливает остальных
        env.notifier.errors.clear()
    run(tmp_path, sc)


def test_unexpected_exception_does_not_stop_pass(tmp_path):
    async def sc(env):
        await add(env, env.alice, timedelta(hours=5), "A")
        await add(env, env.bob, timedelta(hours=5), "B")
        env.clock.advance(hours=3, minutes=1)
        env.notifier.errors[1] = RuntimeError("boom")
        stats = await env.reminders.dispatch_due()
        assert stats.sent == 1 and stats.retried == 1
    run(tmp_path, sc)


def test_snooze(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(hours=5))
        at = await env.reminders.snooze(env.alice.id, d.id, 60)
        assert at == T0 + timedelta(hours=1)
        await env.reminders.snooze(env.alice.id, d.id, 180)            # заменяет прежнее
        snoozes = [r for r in await pending(env, env.alice, d) if r.kind == "snooze"]
        assert len(snoozes) == 1 and snoozes[0].remind_at == T0 + timedelta(hours=3)
        with pytest.raises(ReminderError):
            await env.reminders.snooze(env.alice.id, d.id, 1440)         # после срока
        with pytest.raises(ReminderError):
            await env.reminders.snooze(env.alice.id, d.id, 5)            # недопустимо
        env.clock.advance(hours=3, minutes=1)
        stats = await env.reminders.dispatch_due()
        assert stats.sent == 1                                           # snooze и «за 2 ч» совпали -> одно
        with pytest.raises(ReminderError):
            await env.reminders.snooze(env.bob.id, d.id, 60)             # чужое задание
        await env.deadlines.set_done(env.alice, d.id, True)
        with pytest.raises(ReminderError):
            await env.reminders.snooze(env.alice.id, d.id, 60)
    run(tmp_path, sc)


def test_reconcile_backfills_existing_deadlines(tmp_path):
    async def sc(env):
        # задание создано «до этапа 3»: напрямую через репозиторий, без хуков
        did = await env.drepo.create(env.alice.id, "Прога", "старое", None,
                                     T0 + timedelta(days=10), None, 2)
        assert await env.rrepo.list_for(did, env.alice.id) == []
        await env.reminders.reconcile()
        assert len(await env.rrepo.list_for(did, env.alice.id)) == 4
        await env.reminders.reconcile()
        assert len(await env.rrepo.list_for(did, env.alice.id)) == 4
    run(tmp_path, sc)


def test_stale_reminder_is_skipped_and_replanned(tmp_path):
    async def sc(env):
        d = await add(env, env.alice, timedelta(days=10))
        # имитация сбоя между изменением срока и пересчётом: срок поменяли в обход сервиса
        async with env.db.transaction() as conn:
            await conn.execute("UPDATE deadlines SET due_at = ? WHERE id = ?",
                               ("2026-12-30T12:00:00Z", d.id))
        env.clock.advance(days=3, hours=1)       # созрело старое напоминание «за 7 дней»
        stats = await env.reminders.dispatch_due()
        assert stats.sent == 0 and stats.skipped == 1
        rows = await env.rrepo.list_for(d.id, env.alice.id)
        for r in rows:
            assert r.remind_at == datetime(2026, 12, 30, 12, tzinfo=timezone.utc) - timedelta(minutes=r.offset_minutes)
    run(tmp_path, sc)


def test_per_user_state_on_shared_deadline(tmp_path):
    """Имитация общего задания: у Боба своя строка статуса. Его настройки не влияют на Алису."""
    async def sc(env):
        d = await add(env, env.alice, timedelta(hours=5))
        async with env.db.transaction() as conn:
            await conn.execute("INSERT INTO deadline_statuses (deadline_id, user_id) VALUES (?, ?)",
                               (d.id, env.bob.id))
        await env.reminders.schedule(env.bob.id, d.id, d.due_at)
        await env.deadlines.set_reminders_enabled(env.bob, d.id, False)    # Боб выключил
        await env.deadlines.set_done(env.alice, d.id, False)
        assert len(await pending(env, env.alice, d)) == 1
        assert await pending(env, env.bob, d) == []
        env.clock.advance(hours=3, minutes=1)
        await env.reminders.dispatch_due()
        assert [s[0] for s in env.notifier.sent] == [1]
    run(tmp_path, sc)
