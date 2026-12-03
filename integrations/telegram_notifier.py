"""Отправка напоминаний через Telegram Bot API (реализация интерфейса Notifier)."""
from __future__ import annotations

import asyncio

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)

from keyboards.reminders import notification_kb
from services.notifier import PermanentSendError, ReminderNotification, TransientSendError
from utils.formatting import render_reminder


class TelegramNotifier:
    def __init__(self, bot: Bot) -> None:
        self._bot = bot

    async def send_reminder(self, notification: ReminderNotification) -> None:
        text = render_reminder(notification.deadline, notification.now, notification.timezone)
        try:
            await self._bot.send_message(
                notification.telegram_id,
                text,
                reply_markup=notification_kb(notification.deadline.id),
            )
        except TelegramRetryAfter as exc:
            raise TransientSendError("Telegram flood control", retry_after=exc.retry_after) from exc
        except TelegramForbiddenError as exc:      # пользователь заблокировал бота
            raise PermanentSendError(f"Forbidden: {exc}") from exc
        except TelegramBadRequest as exc:          # чат не найден и т.п.
            raise PermanentSendError(f"BadRequest: {exc}") from exc
        except (TelegramNetworkError, TelegramServerError, asyncio.TimeoutError) as exc:
            raise TransientSendError(f"{type(exc).__name__}: {exc}") from exc
        except TelegramAPIError as exc:            # прочее — повторим, но с лимитом попыток
            raise TransientSendError(f"{type(exc).__name__}: {exc}") from exc
