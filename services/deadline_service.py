"""Бизнес-логика заданий: валидация, права доступа, правила статусов.

Сервис не знает про Telegram. Время получает через clock — в тестах подставляем
фиксированное. Именно здесь (create / update_field / set_done / delete) на этапе 3
будет пересчитываться расписание напоминаний.
"""
from __future__ import annotations

import logging
import math
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol
from urllib.parse import urlparse

from database.models import (
    PRIORITY_HIGH,
    PRIORITY_LOW,
    STATUS_ACTIVE,
    STATUS_DONE,
    Deadline,
    User,
)
from database.repositories.deadline_repository import EDITABLE_COLUMNS, DeadlineRepository
from utils.datetime_utils import end_of_day, parse_user_datetime, to_db, utcnow

logger = logging.getLogger(__name__)

MAX_SUBJECT = 100
MAX_TITLE = 200
MAX_DESCRIPTION = 1000
MAX_URL = 500

DATE_HINT = (
    "Не получилось разобрать дату. Примеры:\n"
    "• 10.12.2026 18:00\n"
    "• 10.12 (время будет 23:59)\n"
    "• завтра 12:00"
)


class DeadlineValidationError(ValueError):
    """Ошибка ввода; текст сообщения можно показывать пользователю."""


class DeadlineNotFoundError(LookupError):
    pass


class PermissionDeniedError(PermissionError):
    pass


@dataclass(frozen=True, slots=True)
class Page:
    items: list[Deadline]
    total: int
    page: int     # нумерация с 0
    pages: int


# ---------- валидаторы (чистые функции) ----------

def validate_subject(raw: str) -> str:
    value = " ".join(raw.split())
    if not value:
        raise DeadlineValidationError("Предмет не может быть пустым.")
    if len(value) > MAX_SUBJECT:
        raise DeadlineValidationError(f"Слишком длинно: максимум {MAX_SUBJECT} символов.")
    return value


def validate_title(raw: str) -> str:
    value = " ".join(raw.split())
    if not value:
        raise DeadlineValidationError("Название не может быть пустым.")
    if len(value) > MAX_TITLE:
        raise DeadlineValidationError(f"Слишком длинно: максимум {MAX_TITLE} символов.")
    return value


def validate_description(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    if len(value) > MAX_DESCRIPTION:
        raise DeadlineValidationError(f"Слишком длинно: максимум {MAX_DESCRIPTION} символов.")
    return value


def validate_url(raw: str | None) -> str | None:
    if raw is None:
        return None
    value = raw.strip()
    if not value:
        return None
    if any(ch.isspace() for ch in value):
        raise DeadlineValidationError("В ссылке не должно быть пробелов.")
    if "://" not in value:
        value = "https://" + value
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or "." not in parsed.netloc:
        raise DeadlineValidationError("Это не похоже на ссылку. Пример: https://github.com/...")
    if len(value) > MAX_URL:
        raise DeadlineValidationError(f"Ссылка слишком длинная: максимум {MAX_URL} символов.")
    return value


def validate_priority(raw: int) -> int:
    if raw not in range(PRIORITY_HIGH, PRIORITY_LOW + 1):
        raise DeadlineValidationError("Приоритет должен быть от 1 до 3.")
    return raw


class ReminderHooks(Protocol):
    """Что DeadlineService ждёт от подсистемы напоминаний (реализует ReminderService)."""

    async def schedule(self, user_id: int, deadline_id: int, due_at: datetime) -> None: ...
    async def cancel(self, user_id: int, deadline_id: int) -> None: ...
    async def reschedule_deadline(self, deadline_id: int) -> None: ...


class DeadlineService:
    def __init__(
        self,
        repo: DeadlineRepository,
        clock: Callable[[], datetime] = utcnow,
        reminders: ReminderHooks | None = None,
    ) -> None:
        self._repo = repo
        self._clock = clock
        self._reminders = reminders

    async def _run_hook(self, make_call: Callable[[ReminderHooks], Awaitable[None]]) -> None:
        """Сбой планирования не должен ломать основное действие пользователя:
        расхождения исправит reconcile() при следующем старте бота."""
        if self._reminders is None:
            return
        try:
            await make_call(self._reminders)
        except Exception:
            logger.exception("Не удалось обновить напоминания")

    def now(self) -> datetime:
        return self._clock()

    # ---------- даты ----------

    def parse_due(self, tz_name: str, text: str) -> datetime:
        """Текст пользователя -> срок сдачи (UTC). Срок должен быть в будущем."""
        try:
            due = parse_user_datetime(text, tz_name, self._clock())
        except ValueError:
            raise DeadlineValidationError(DATE_HINT) from None
        return self._ensure_future(due)

    def due_in_days(self, tz_name: str, days: int) -> datetime:
        """Быстрый выбор: 23:59 через N дней."""
        return self._ensure_future(end_of_day(tz_name, self._clock(), days))

    def _ensure_future(self, due: datetime) -> datetime:
        if due <= self._clock():
            raise DeadlineValidationError("Эта дата уже прошла. Укажи будущие дату и время.")
        return due

    # ---------- создание ----------

    async def create(
        self,
        user: User,
        *,
        subject: str,
        title: str,
        description: str | None,
        due_at: datetime,
        url: str | None,
        priority: int,
    ) -> Deadline:
        # Повторная проверка: сервис не должен доверять вызывающему коду.
        deadline_id = await self._repo.create(
            owner_id=user.id,
            subject=validate_subject(subject),
            title=validate_title(title),
            description=validate_description(description),
            due_at=self._ensure_future(due_at),
            url=validate_url(url),
            priority=validate_priority(priority),
        )
        deadline = await self._repo.get_for_user(user.id, deadline_id)
        assert deadline is not None
        await self._run_hook(lambda h: h.schedule(user.id, deadline.id, deadline.due_at))
        return deadline

    # ---------- чтение ----------

    async def get(self, user: User, deadline_id: int) -> Deadline | None:
        return await self._repo.get_for_user(user.id, deadline_id)

    async def list_page(self, user: User, status: str, page: int, page_size: int) -> Page:
        total = await self._repo.count_for_user(user.id, status)
        pages = max(1, math.ceil(total / page_size))
        page = min(max(page, 0), pages - 1)   # номер страницы мог устареть после удаления
        items = await self._repo.list_for_user(user.id, status, page_size, page * page_size)
        return Page(items=items, total=total, page=page, pages=pages)

    async def recent_subjects(self, user: User, limit: int = 6) -> list[str]:
        return await self._repo.recent_subjects(user.id, limit)

    # ---------- изменение ----------

    @staticmethod
    def can_edit(deadline: Deadline, user: User) -> bool:
        # Сейчас редактирует только владелец личного задания. Для общих заданий
        # здесь добавятся права администраторов группы.
        return deadline.owner_id == user.id

    async def update_field(
        self, user: User, deadline_id: int, field: str, raw: str | int | None
    ) -> Deadline:
        if field not in EDITABLE_COLUMNS:
            raise ValueError(f"Поле {field!r} нельзя редактировать")
        deadline = await self._repo.get_for_user(user.id, deadline_id)
        if deadline is None:
            raise DeadlineNotFoundError(deadline_id)
        if not self.can_edit(deadline, user):
            raise PermissionDeniedError(deadline_id)

        value = self._validate_field(field, raw, user.timezone)
        if not await self._repo.update_field(deadline_id, user.id, field, value):
            raise DeadlineNotFoundError(deadline_id)

        updated = await self._repo.get_for_user(user.id, deadline_id)
        if updated is None:
            raise DeadlineNotFoundError(deadline_id)
        if field == "due_at":
            await self._run_hook(lambda h: h.reschedule_deadline(deadline_id))
        return updated

    def _validate_field(
        self, field: str, raw: str | int | None, tz_name: str
    ) -> str | int | None:
        if field == "priority":
            if not isinstance(raw, int):
                raise DeadlineValidationError("Приоритет должен быть от 1 до 3.")
            return validate_priority(raw)
        text = "" if raw is None else str(raw)
        if field == "subject":
            return validate_subject(text)
        if field == "title":
            return validate_title(text)
        if field == "description":
            return validate_description(raw if isinstance(raw, str) else None)
        if field == "url":
            return validate_url(raw if isinstance(raw, str) else None)
        if field == "due_at":
            return to_db(self.parse_due(tz_name, text))
        raise ValueError(field)

    async def set_done(self, user: User, deadline_id: int, done: bool) -> bool:
        """True — статус изменился; False — уже был таким (или задания нет)."""
        if done:
            changed = await self._repo.set_status(user.id, deadline_id, STATUS_DONE, self._clock())
            if changed:
                await self._run_hook(lambda h: h.cancel(user.id, deadline_id))
            return changed
        changed = await self._repo.set_status(user.id, deadline_id, STATUS_ACTIVE, None)
        if changed:
            deadline = await self._repo.get_for_user(user.id, deadline_id)
            if deadline is not None and deadline.reminders_enabled:
                await self._run_hook(lambda h: h.schedule(user.id, deadline_id, deadline.due_at))
        return changed

    async def set_reminders_enabled(self, user: User, deadline_id: int, enabled: bool) -> bool:
        """Личный выключатель напоминаний по заданию. True — значение изменилось."""
        changed = await self._repo.set_reminders_enabled(user.id, deadline_id, enabled)
        if not changed:
            return False
        deadline = await self._repo.get_for_user(user.id, deadline_id)
        if deadline is None:
            return True
        if enabled and not deadline.is_done:
            await self._run_hook(lambda h: h.schedule(user.id, deadline_id, deadline.due_at))
        elif not enabled:
            await self._run_hook(lambda h: h.cancel(user.id, deadline_id))
        return True

    async def delete(self, user: User, deadline_id: int) -> bool:
        return await self._repo.delete(deadline_id, user.id)
