"""Общие вещи для обработчиков."""
from __future__ import annotations

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import InlineKeyboardMarkup, Message

from keyboards.main_menu import MENU_BUTTONS

# «Обычный текст» для шагов диалога: не кнопка меню и не команда. Благодаря этому
# нажатие кнопки меню или /команды посреди диалога не воспринимается как ответ на вопрос.
PLAIN_TEXT = F.text & ~F.text.in_(MENU_BUTTONS) & ~F.text.startswith("/")


async def safe_edit(message: Message, text: str, markup: InlineKeyboardMarkup) -> None:
    """edit_text падает, если текст не изменился (повторное нажатие) — гасим это."""
    try:
        await message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as exc:
        if "message is not modified" not in str(exc):
            raise
