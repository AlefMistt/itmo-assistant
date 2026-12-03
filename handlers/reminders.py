"""Напоминания в интерфейсе: кнопки под уведомлением и экран настроек."""
from __future__ import annotations

import logging
from html import escape

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from database.models import UserSettings
from handlers.common import safe_edit
from handlers.settings import render_settings
from keyboards.reminders import (
    CB_SET_REMINDERS,
    RmCb,
    RsCb,
    notification_kb,
    reminder_settings_kb,
    snooze_kb,
)
from keyboards.settings import settings_kb
from services.deadline_service import DeadlineService
from services.reminder_service import ReminderError, ReminderService
from services.user_service import UserService
from utils.formatting import format_local, format_offset

logger = logging.getLogger(__name__)
router = Router(name="reminders")

NEED_START = "Сначала отправь /start."


def render_reminder_settings(settings: UserSettings) -> str:
    status = "включены ✅" if settings.reminders_enabled else "выключены 🔕"
    if settings.offsets_minutes:
        offsets = ", ".join(format_offset(m) for m in settings.offsets_minutes)
    else:
        offsets = "—"
    return (
        "🔔 <b>Напоминания</b>\n\n"
        f"Статус: {status}\n"
        f"Напоминать за: {offsets}\n\n"
        "Нажимай на интервалы, чтобы включать и выключать их. Изменения применяются "
        "ко всем твоим активным заданиям. Уже отправленные напоминания повторно не придут."
    )


async def _ctx(callback: CallbackQuery, user_service: UserService):
    user = await user_service.get(callback.from_user.id)
    if user is None:
        await callback.answer(NEED_START, show_alert=True)
        return None
    if not isinstance(callback.message, Message):
        await callback.answer()
        return None
    return user, callback.message


# ---------- экран настроек ----------

@router.callback_query(F.data == CB_SET_REMINDERS)
async def open_reminder_settings(
    callback: CallbackQuery, user_service: UserService, reminder_service: ReminderService
) -> None:
    ctx = await _ctx(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    await callback.answer()
    settings = await reminder_service.get_settings(user.id)
    await safe_edit(message, render_reminder_settings(settings), reminder_settings_kb(settings))


@router.callback_query(RsCb.filter())
async def reminder_settings_action(
    callback: CallbackQuery, callback_data: RsCb,
    user_service: UserService, reminder_service: ReminderService,
) -> None:
    ctx = await _ctx(callback, user_service)
    if ctx is None:
        return
    user, message = ctx

    if callback_data.action == "back":
        await callback.answer()
        await safe_edit(message, render_settings(user), settings_kb())
        return

    try:
        if callback_data.action == "toggle":
            current = await reminder_service.get_settings(user.id)
            settings = await reminder_service.set_enabled(user.id, not current.reminders_enabled)
        elif callback_data.action == "tog":
            settings = await reminder_service.toggle_offset(user.id, callback_data.value)
        elif callback_data.action == "reset":
            settings = await reminder_service.reset_offsets(user.id)
        else:
            await callback.answer()
            return
    except ReminderError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    await callback.answer("Сохранено")
    await safe_edit(message, render_reminder_settings(settings), reminder_settings_kb(settings))


# ---------- кнопки под уведомлением ----------

async def _edit_markup(message: Message, markup: InlineKeyboardMarkup) -> None:
    try:
        await message.edit_reply_markup(reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc):
            raise


@router.callback_query(RmCb.filter(F.action == "done"))
async def notification_done(
    callback: CallbackQuery, callback_data: RmCb,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    ctx = await _ctx(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    deadline = await deadline_service.get(user, callback_data.id)
    if deadline is None:
        await callback.answer("Задание уже удалено.", show_alert=True)
        await _edit_markup(message, InlineKeyboardMarkup(inline_keyboard=[]))
        return
    changed = await deadline_service.set_done(user, deadline.id, True)
    await callback.answer("Отмечено выполненным ✅" if changed else "Уже отмечено")
    await safe_edit(
        message,
        f"✅ Выполнено: <b>{escape(deadline.subject)}</b> — {escape(deadline.title)}",
        InlineKeyboardMarkup(inline_keyboard=[]),
    )


@router.callback_query(RmCb.filter(F.action == "later"))
async def notification_later(callback: CallbackQuery, callback_data: RmCb) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await _edit_markup(callback.message, snooze_kb(callback_data.id))


@router.callback_query(RmCb.filter(F.action == "back"))
async def notification_back(callback: CallbackQuery, callback_data: RmCb) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await _edit_markup(callback.message, notification_kb(callback_data.id))


@router.callback_query(RmCb.filter(F.action == "snooze"))
async def notification_snooze(
    callback: CallbackQuery, callback_data: RmCb,
    user_service: UserService, reminder_service: ReminderService,
) -> None:
    ctx = await _ctx(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    try:
        remind_at = await reminder_service.snooze(user.id, callback_data.id, callback_data.value)
    except ReminderError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    await callback.answer("Напомню позже ⏰")
    when = format_local(remind_at, user.timezone)
    base_text = message.html_text.split("\n\n💤")[0]   # повторное «позже» заменяет прежнюю пометку
    await safe_edit(
        message,
        f"{base_text}\n\n💤 Напомню {when} ({escape(user.timezone)})",
        notification_kb(callback_data.id),
    )
