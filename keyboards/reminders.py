"""Клавиатуры уведомлений и экрана настроек напоминаний."""
from __future__ import annotations

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.models import OFFSET_PRESETS, UserSettings
from keyboards.deadlines import VIEW_ACTIVE, DlCb
from utils.formatting import format_offset

CB_SET_REMINDERS = "settings:reminders"   # кнопка в общем экране настроек
SNOOZE_LABELS = {60: "Через 1 час", 180: "Через 3 часа", 1440: "Через сутки"}


class RmCb(CallbackData, prefix="rm"):
    """Кнопки под уведомлением: done | later | snooze | back."""

    action: str
    id: int
    value: int = 0


class RsCb(CallbackData, prefix="rs"):
    """Экран настроек напоминаний: toggle | tog | reset | back."""

    action: str
    value: int = 0


def notification_kb(deadline_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="✅ Выполнено", callback_data=RmCb(action="done", id=deadline_id).pack()),
        InlineKeyboardButton(
            text="👁 Открыть",
            callback_data=DlCb(action="open", id=deadline_id, view=VIEW_ACTIVE, page=0).pack()),
    )
    builder.row(InlineKeyboardButton(
        text="⏰ Напомнить позже", callback_data=RmCb(action="later", id=deadline_id).pack()))
    return builder.as_markup()


def snooze_kb(deadline_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for minutes, label in SNOOZE_LABELS.items():
        builder.button(
            text=label, callback_data=RmCb(action="snooze", id=deadline_id, value=minutes))
    builder.adjust(1)
    builder.row(InlineKeyboardButton(
        text="◀ Назад", callback_data=RmCb(action="back", id=deadline_id).pack()))
    return builder.as_markup()


def reminder_settings_kb(settings: UserSettings) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    toggle_text = "🔕 Выключить напоминания" if settings.reminders_enabled else "🔔 Включить напоминания"
    builder.row(InlineKeyboardButton(text=toggle_text, callback_data=RsCb(action="toggle").pack()))
    for minutes in OFFSET_PRESETS:
        mark = "✅" if minutes in settings.offsets_minutes else "⬜"
        builder.button(
            text=f"{mark} за {format_offset(minutes)}",
            callback_data=RsCb(action="tog", value=minutes))
    builder.adjust(1, 2)
    builder.row(InlineKeyboardButton(
        text="↺ По умолчанию", callback_data=RsCb(action="reset").pack()))
    builder.row(InlineKeyboardButton(text="◀ Назад", callback_data=RsCb(action="back").pack()))
    return builder.as_markup()
