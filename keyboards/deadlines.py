"""Inline-клавиатуры раздела «Дедлайны»."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from aiogram.filters.callback_data import CallbackData
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from database.models import PRIORITY_HIGH, PRIORITY_LOW, PRIORITY_NORMAL, Deadline
from keyboards.settings import CB_CANCEL
from services.deadline_service import Page
from utils.formatting import PRIORITY_TITLES, list_item_label

VIEW_ACTIVE = "a"
VIEW_DONE = "d"
PAGE_SIZE = 5   # заданий на странице списка (используется и в тексте, и в кнопках)

# Поля, доступные для редактирования: (ключ колонки, подпись кнопки)
EDIT_FIELDS: list[tuple[str, str]] = [
    ("subject", "Предмет"),
    ("title", "Название"),
    ("description", "Описание"),
    ("due_at", "Срок сдачи"),
    ("url", "Ссылка"),
    ("priority", "Приоритет"),
]
CLEARABLE_FIELDS = frozenset({"description", "url"})


class DlCb(CallbackData, prefix="dl"):
    """Действия над существующими заданиями (список, карточка, правка).

    action: list | open | done | undo | del | delok | edit | field | prio | clear | rem_on | rem_off | noop
    view:   a (активные) / d (выполненные) — куда вернуться по кнопке «К списку»
    """

    action: str
    id: int = 0
    view: str = VIEW_ACTIVE
    page: int = 0
    field: str = ""


class CrCb(CallbackData, prefix="cr"):
    """Шаги создания задания: sub | skip | due | prio."""

    action: str
    value: int = 0


def _cancel_button() -> InlineKeyboardButton:
    return InlineKeyboardButton(text="Отмена", callback_data=CB_CANCEL)


# ---------- список и карточка ----------

def list_kb(page: Page, view: str, now: datetime) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for index, item in enumerate(page.items):
        number = _item_number(page, index)
        builder.row(InlineKeyboardButton(
            text=list_item_label(item, number, now),
            callback_data=DlCb(action="open", id=item.id, view=view, page=page.page).pack(),
        ))
    if page.pages > 1:
        nav: list[InlineKeyboardButton] = []
        if page.page > 0:
            nav.append(InlineKeyboardButton(
                text="◀", callback_data=DlCb(action="list", view=view, page=page.page - 1).pack()))
        nav.append(InlineKeyboardButton(
            text=f"{page.page + 1}/{page.pages}", callback_data=DlCb(action="noop").pack()))
        if page.page < page.pages - 1:
            nav.append(InlineKeyboardButton(
                text="▶", callback_data=DlCb(action="list", view=view, page=page.page + 1).pack()))
        builder.row(*nav)
    return builder.as_markup()


def _item_number(page: Page, index: int) -> int:
    return page.page * PAGE_SIZE + index + 1


def card_kb(deadline: Deadline, view: str, page: int, can_edit: bool) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if deadline.is_done:
        builder.row(InlineKeyboardButton(
            text="↩️ Вернуть в активные",
            callback_data=DlCb(action="undo", id=deadline.id, view=view, page=page).pack()))
    else:
        builder.row(InlineKeyboardButton(
            text="✅ Выполнено",
            callback_data=DlCb(action="done", id=deadline.id, view=view, page=page).pack()))
    if not deadline.is_done:
        if deadline.reminders_enabled:
            builder.row(InlineKeyboardButton(
                text="🔕 Выключить напоминания",
                callback_data=DlCb(action="rem_off", id=deadline.id, view=view, page=page).pack()))
        else:
            builder.row(InlineKeyboardButton(
                text="🔔 Включить напоминания",
                callback_data=DlCb(action="rem_on", id=deadline.id, view=view, page=page).pack()))
    if can_edit:
        builder.row(
            InlineKeyboardButton(
                text="✏️ Изменить",
                callback_data=DlCb(action="edit", id=deadline.id, view=view, page=page).pack()),
            InlineKeyboardButton(
                text="🗑 Удалить",
                callback_data=DlCb(action="del", id=deadline.id, view=view, page=page).pack()),
        )
    builder.row(InlineKeyboardButton(
        text="◀ К списку", callback_data=DlCb(action="list", view=view, page=page).pack()))
    return builder.as_markup()


def confirm_delete_kb(deadline_id: int, view: str, page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="Да, удалить",
            callback_data=DlCb(action="delok", id=deadline_id, view=view, page=page).pack()),
        InlineKeyboardButton(
            text="Нет",
            callback_data=DlCb(action="open", id=deadline_id, view=view, page=page).pack()),
    )
    return builder.as_markup()


# ---------- редактирование ----------

def edit_fields_kb(deadline_id: int, view: str, page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for field, title in EDIT_FIELDS:
        builder.button(
            text=title,
            callback_data=DlCb(action="field", id=deadline_id, view=view, page=page, field=field))
    builder.adjust(2)
    builder.row(InlineKeyboardButton(
        text="◀ Назад", callback_data=DlCb(action="open", id=deadline_id, view=view, page=page).pack()))
    return builder.as_markup()


def edit_priority_kb(deadline_id: int, view: str, page: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for value in (PRIORITY_HIGH, PRIORITY_NORMAL, PRIORITY_LOW):
        builder.button(
            text=PRIORITY_TITLES[value],
            callback_data=DlCb(action="prio", id=deadline_id, view=view, page=page, field=str(value)))
    builder.adjust(1)
    builder.row(InlineKeyboardButton(
        text="◀ Назад", callback_data=DlCb(action="edit", id=deadline_id, view=view, page=page).pack()))
    return builder.as_markup()


def edit_text_kb(deadline_id: int, view: str, page: int, field: str) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if field in CLEARABLE_FIELDS:
        builder.row(InlineKeyboardButton(
            text="Убрать значение",
            callback_data=DlCb(action="clear", id=deadline_id, view=view, page=page, field=field).pack()))
    builder.row(_cancel_button())
    return builder.as_markup()


# ---------- создание ----------

def subject_kb(subjects: Sequence[str]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for index, subject in enumerate(subjects):
        builder.button(text=subject[:40], callback_data=CrCb(action="sub", value=index))
    builder.adjust(1)
    builder.row(_cancel_button())
    return builder.as_markup()


def skip_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(InlineKeyboardButton(
        text="Пропустить", callback_data=CrCb(action="skip").pack()), _cancel_button())
    return builder.as_markup()


def due_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Сегодня", callback_data=CrCb(action="due", value=0))
    builder.button(text="Завтра", callback_data=CrCb(action="due", value=1))
    builder.button(text="Через неделю", callback_data=CrCb(action="due", value=7))
    builder.adjust(3)
    builder.row(_cancel_button())
    return builder.as_markup()


def create_priority_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for value in (PRIORITY_HIGH, PRIORITY_NORMAL, PRIORITY_LOW):
        builder.button(text=PRIORITY_TITLES[value], callback_data=CrCb(action="prio", value=value))
    builder.adjust(1)
    builder.row(_cancel_button())
    return builder.as_markup()
