"""Напоминания: планирование, отправка, восстановление после перезапуска.

Главные идеи:
* Всё состояние хранится в SQLite (таблица reminders), в памяти его нет —
  поэтому перезапуск ничего не теряет.
* Уведомление считается отправленным только после успешной отправки (status='sent').
  Строка со статусом 'sent' больше никогда не отправляется (и не пересоздаётся —
  это гарантирует уникальный индекс). Цена: если бот упадёт ровно между отправкой и
  записью статуса, уведомление может прийти дважды (доставка «как минимум один раз»).
* У каждого пользователя свои настройки и свои строки reminders — это уже готово
  для общих заданий группы.
* Сервис не знает про Telegram: отправка идёт через интерфейс Notifier.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

from database.models import (
    DEFAULT_OFFSETS,
    KIND_OFFSET,
    OFFSET_PRESETS,
    DueReminder,
    Participation,
    UserSettings,
)
from database.repositories.deadline_repository import DeadlineRepository
from database.repositories.reminder_repository import ReminderRepository
from database.repositories.settings_repository import SettingsRepository
from services.notifier import (
    Notifier,
    PermanentSendError,
    ReminderNotification,
    TransientSendError,
)
from utils.datetime_utils import utcnow

logger = logging.getLogger(__name__)

SNOOZE_CHOICES: tuple[int, ...] = (60, 180, 1440)   # минуты
MAX_ATTEMPTS = 5
BATCH_SIZE = 200


class ReminderError(ValueError):
    """Ошибка, текст которой можно показать пользователю."""


@dataclass(slots=True)
class DispatchStats:
    sent: int = 0
    skipped: int = 0     # неактуальные: выполнено, выключено, срок прошёл, заменены более свежим
    retried: int = 0     # временный сбой, повторим позже
    failed: int = 0      # окончательная неудача

    def any(self) -> bool:
        return bool(self.sent or self.skipped or self.retried or self.failed)


def _retry_delay(attempts: int) -> timedelta:
    return timedelta(seconds=min(60 * 2 ** (attempts - 1), 1800))   # 1, 2, 4, 8, 16 мин (макс. 30)


class ReminderService:
    def __init__(
        self,
        reminders: ReminderRepository,
        settings: SettingsRepository,
        deadlines: DeadlineRepository,
        notifier: Notifier,
        clock: Callable[[], datetime] = utcnow,
        send_delay: float = 0.05,
    ) -> None:
        self._reminders = reminders
        self._settings = settings
        self._deadlines = deadlines
        self._notifier = notifier
        self._clock = clock
        self._send_delay = send_delay   # пауза между сообщениями: лимиты Telegram

    # ================= планирование (хуки для DeadlineService) =================

    async def schedule(self, user_id: int, deadline_id: int, due_at: datetime) -> None:
        """Создание задания, возврат из «выполненных», включение напоминаний."""
        settings = await self._settings.get(user_id)
        await self._rebuild(user_id, deadline_id, due_at, settings)

    async def cancel(self, user_id: int, deadline_id: int) -> None:
        """Задание выполнено или напоминания по нему выключены."""
        await self._reminders.cancel_pending(deadline_id, user_id)

    async def reschedule_deadline(self, deadline_id: int) -> None:
        """Срок изменился: старые напоминания недействительны у всех участников."""
        await self._reminders.delete_all_for_deadline(deadline_id)
        parts = await self._reminders.active_participations(deadline_id=deadline_id)
        await self._rebuild_many(parts)

    async def rebuild_user(self, user_id: int) -> None:
        parts = await self._reminders.active_participations(user_id=user_id)
        await self._rebuild_many(parts)

    async def reconcile(self) -> int:
        """Вызывается при старте: создаёт недостающие напоминания (например, для заданий,
        созданных до появления этой функции) и чинит возможные расхождения. Идемпотентна."""
        parts = await self._reminders.active_participations()
        await self._rebuild_many(parts)
        logger.info("Напоминания сверены: %d активных заданий", len(parts))
        return len(parts)

    async def _rebuild_many(self, parts: list[Participation]) -> None:
        cache: dict[int, UserSettings] = {}
        for part in parts:
            settings = cache.get(part.user_id)
            if settings is None:
                settings = cache[part.user_id] = await self._settings.get(part.user_id)
            await self._rebuild(part.user_id, part.deadline_id, part.due_at, settings)

    async def _rebuild(
        self, user_id: int, deadline_id: int, due_at: datetime, settings: UserSettings
    ) -> None:
        now = self._clock()
        items: list[tuple[int, datetime]] = []
        if settings.reminders_enabled:
            for offset in settings.offsets_minutes:
                remind_at = due_at - timedelta(minutes=offset)
                if remind_at > now:    # интервалы, которые уже «прошли», не планируем
                    items.append((offset, remind_at))
        await self._reminders.replace_offsets(deadline_id, user_id, now, items)

    # ================= настройки пользователя =================

    async def get_settings(self, user_id: int) -> UserSettings:
        return await self._settings.get(user_id)

    async def set_enabled(self, user_id: int, enabled: bool) -> UserSettings:
        await self._settings.set_enabled(user_id, enabled)
        await self.rebuild_user(user_id)
        return await self._settings.get(user_id)

    async def toggle_offset(self, user_id: int, minutes: int) -> UserSettings:
        if minutes not in OFFSET_PRESETS:
            raise ReminderError("Такого интервала нет в списке.")
        current = set((await self._settings.get(user_id)).offsets_minutes)
        if minutes in current:
            if len(current) == 1:
                raise ReminderError(
                    "Должен остаться хотя бы один интервал. Чтобы отключить всё, "
                    "выключи напоминания целиком."
                )
            current.discard(minutes)
        else:
            current.add(minutes)
        await self._settings.set_offsets(user_id, current)
        await self.rebuild_user(user_id)
        return await self._settings.get(user_id)

    async def reset_offsets(self, user_id: int) -> UserSettings:
        await self._settings.set_offsets(user_id, DEFAULT_OFFSETS)
        await self.rebuild_user(user_id)
        return await self._settings.get(user_id)

    # ================= «Напомнить позже» =================

    async def snooze(self, user_id: int, deadline_id: int, minutes: int) -> datetime:
        if minutes not in SNOOZE_CHOICES:
            raise ReminderError("Недопустимый интервал.")
        deadline = await self._deadlines.get_for_user(user_id, deadline_id)
        if deadline is None:
            raise ReminderError("Задание не найдено — возможно, оно удалено.")
        if deadline.is_done:
            raise ReminderError("Задание уже выполнено.")
        remind_at = self._clock() + timedelta(minutes=minutes)
        if remind_at >= deadline.due_at:
            raise ReminderError("К этому времени срок уже наступит. Выбери меньший интервал.")
        await self._reminders.replace_snooze(deadline_id, user_id, remind_at)
        return remind_at

    # ================= отправка =================

    async def dispatch_due(self) -> DispatchStats:
        """Один проход: отправляет все созревшие напоминания.

        Для каждой пары (задание, пользователь) отправляется ОДНО уведомление — самое
        свежее из созревших. Остальные (пропущенные, пока бот был выключен) помечаются
        skipped: пять сообщений подряд про одно и то же задание — это спам.
        Ошибка одного пользователя не мешает остальным.
        """
        now = self._clock()
        stats = DispatchStats()
        rows = await self._reminders.due_batch(now, BATCH_SIZE)
        if not rows:
            return stats

        groups: dict[tuple[int, int], list[DueReminder]] = {}
        for row in rows:
            groups.setdefault((row.deadline_id, row.user_id), []).append(row)

        stale_deadlines: set[int] = set()
        for group in groups.values():
            group.sort(key=lambda r: (r.remind_at, r.reminder_id))
            chosen, superseded = group[-1], group[:-1]
            if superseded:
                await self._reminders.mark_skipped([r.reminder_id for r in superseded])
                stats.skipped += len(superseded)
            try:
                await self._process(chosen, now, stats, stale_deadlines)
            except Exception:   # одна проблемная запись не должна ронять весь проход
                logger.exception("Ошибка обработки напоминания %s", chosen.reminder_id)

        for deadline_id in stale_deadlines:
            await self.reschedule_deadline(deadline_id)
        return stats

    async def _process(
        self, rem: DueReminder, now: datetime, stats: DispatchStats, stale: set[int]
    ) -> None:
        deadline = rem.deadline
        skip_reason: str | None = None
        if deadline.is_done:
            skip_reason = "задание выполнено"
        elif not deadline.reminders_enabled or not rem.user_enabled:
            skip_reason = "напоминания выключены"
        elif deadline.due_at <= now:
            skip_reason = "срок уже прошёл"
        elif (
            rem.kind == KIND_OFFSET
            and deadline.due_at - timedelta(minutes=rem.offset_minutes) != rem.remind_at
        ):
            skip_reason = "напоминание устарело (срок менялся)"
            stale.add(rem.deadline_id)
        if skip_reason:
            logger.info("Напоминание %s пропущено: %s", rem.reminder_id, skip_reason)
            await self._reminders.mark_skipped([rem.reminder_id])
            stats.skipped += 1
            return

        if rem.next_attempt_at is not None and rem.next_attempt_at > now:
            return   # ждём времени повторной попытки

        notification = ReminderNotification(rem.telegram_id, deadline, rem.timezone, now)
        try:
            await self._notifier.send_reminder(notification)
        except PermanentSendError as exc:
            logger.warning("Напоминание %s не доставить: %s", rem.reminder_id, exc)
            await self._reminders.mark_failed(rem.reminder_id, str(exc))
            stats.failed += 1
        except TransientSendError as exc:
            await self._handle_transient(rem, now, exc, stats)
        except Exception as exc:   # неожиданное = считаем временным, но с лимитом попыток
            logger.exception("Неожиданная ошибка отправки %s", rem.reminder_id)
            await self._handle_transient(rem, now, TransientSendError(repr(exc)), stats)
        else:
            await self._reminders.mark_sent(rem.reminder_id, self._clock())
            stats.sent += 1
            if self._send_delay:
                await asyncio.sleep(self._send_delay)

    async def _handle_transient(
        self, rem: DueReminder, now: datetime, exc: TransientSendError, stats: DispatchStats
    ) -> None:
        if exc.retry_after is not None:
            # Telegram просит подождать: это не «неудача», попытку не засчитываем
            attempts = rem.attempts
            delay = timedelta(seconds=exc.retry_after + 1)
        else:
            attempts = rem.attempts + 1
            delay = _retry_delay(attempts)
        if attempts >= MAX_ATTEMPTS:
            logger.warning("Напоминание %s: исчерпаны попытки (%s)", rem.reminder_id, exc)
            await self._reminders.mark_failed(rem.reminder_id, f"attempts exceeded: {exc}")
            stats.failed += 1
            return
        logger.warning("Напоминание %s: временный сбой, повтор через %s (%s)", rem.reminder_id, delay, exc)
        await self._reminders.schedule_retry(rem.reminder_id, attempts, now + delay, str(exc))
        stats.retried += 1

    async def run_forever(self, interval: float = 20.0) -> None:
        """Фоновый цикл. Останавливается отменой задачи (CancelledError)."""
        logger.info("Планировщик напоминаний запущен (интервал %.0f с)", interval)
        while True:
            try:
                stats = await self.dispatch_due()
                if stats.any():
                    logger.info(
                        "Напоминания: отправлено=%d пропущено=%d повторов=%d сбоев=%d",
                        stats.sent, stats.skipped, stats.retried, stats.failed,
                    )
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Сбой прохода планировщика напоминаний")
            await asyncio.sleep(interval)
