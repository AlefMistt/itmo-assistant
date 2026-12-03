"""Интерфейс отправки уведомлений.

Сервис напоминаний знает только этот интерфейс и не импортирует aiogram.
Реализация для Telegram — integrations/telegram_notifier.py. При переезде на другую
платформу (или в тестах) подставляется другая реализация.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from database.models import Deadline


class PermanentSendError(Exception):
    """Отправить нельзя и повторять бессмысленно (бот заблокирован, чат недоступен)."""


class TransientSendError(Exception):
    """Временный сбой (сеть, таймаут, лимиты Telegram) — стоит повторить позже."""

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class ReminderNotification:
    telegram_id: int
    deadline: Deadline
    timezone: str
    now: datetime


class Notifier(Protocol):
    async def send_reminder(self, notification: ReminderNotification) -> None:
        """Отправляет напоминание. Бросает PermanentSendError / TransientSendError."""
        ...
