"""Настройки: группа и часовой пояс (также используется при регистрации)."""
from __future__ import annotations

import logging
from html import escape

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from database.models import User
from handlers.common import PLAIN_TEXT, safe_edit
from keyboards.main_menu import BTN_SETTINGS, main_menu_kb
from keyboards.settings import (
    CB_SET_GROUP,
    CB_SET_TZ,
    CB_TZ_MANUAL,
    CB_TZ_PREFIX,
    cancel_kb,
    settings_kb,
    timezone_kb,
)
from services.user_service import InvalidGroupError, InvalidTimezoneError, UserService
from states.profile_states import ProfileStates
from utils.datetime_utils import local_time_str

logger = logging.getLogger(__name__)
router = Router(name="settings")


def render_settings(user: User) -> str:
    group = escape(user.group_number) if user.group_number else "не указана"
    return (
        "⚙️ <b>Настройки</b>\n\n"
        f"Группа: <b>{group}</b>\n"
        f"Часовой пояс: <b>{escape(user.timezone)}</b> "
        f"(сейчас там {local_time_str(user.timezone)})"
    )


async def _show_settings(message: Message, user_service: UserService, tg_id: int) -> None:
    user = await user_service.get(tg_id)
    if user is None:
        await message.answer("Сначала отправь /start.")
        return
    await message.answer(render_settings(user), reply_markup=settings_kb())


@router.message(F.text == BTN_SETTINGS)
async def open_settings(message: Message, state: FSMContext, user_service: UserService) -> None:
    await state.clear()
    if message.from_user:
        await _show_settings(message, user_service, message.from_user.id)


# ---------- группа ----------

@router.callback_query(F.data == CB_SET_GROUP)
async def ask_group(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(ProfileStates.waiting_group)
    if isinstance(callback.message, Message):
        await callback.message.answer(
            "Напиши номер группы латиницей, например <code>M3100</code>.",
            reply_markup=cancel_kb(),
        )


@router.message(StateFilter(ProfileStates.waiting_group), PLAIN_TEXT)
async def receive_group(message: Message, state: FSMContext, user_service: UserService) -> None:
    if message.from_user is None or message.text is None:
        return
    try:
        group = await user_service.set_group(message.from_user.id, message.text)
    except InvalidGroupError:
        await message.answer(
            "Не похоже на номер группы. Нужны латинские буквы и цифры, "
            "например <code>M3100</code>. Попробуй ещё раз или нажми «Отмена».",
            reply_markup=cancel_kb(),
        )
        return
    await state.clear()
    await message.answer(
        f"Группа сохранена: <b>{escape(group)}</b> ✅", reply_markup=main_menu_kb()
    )


# ---------- часовой пояс ----------

@router.callback_query(F.data == CB_SET_TZ)
async def ask_timezone(callback: CallbackQuery) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await safe_edit(callback.message, "Выбери часовой пояс:", timezone_kb())


@router.callback_query(F.data == CB_TZ_MANUAL)
async def ask_timezone_manual(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(ProfileStates.waiting_timezone)
    if isinstance(callback.message, Message):
        await callback.message.answer(
            "Напиши название пояса в формате IANA, например "
            "<code>Europe/Athens</code> или <code>Asia/Almaty</code>.",
            reply_markup=cancel_kb(),
        )


@router.callback_query(F.data.startswith(CB_TZ_PREFIX))
async def choose_timezone(
    callback: CallbackQuery, user_service: UserService
) -> None:
    tz_name = (callback.data or "")[len(CB_TZ_PREFIX):]
    try:
        await user_service.set_timezone(callback.from_user.id, tz_name)
    except InvalidTimezoneError:
        await callback.answer("Неизвестный часовой пояс", show_alert=True)
        return
    await callback.answer("Сохранено")
    user = await user_service.get(callback.from_user.id)
    if user and isinstance(callback.message, Message):
        await safe_edit(callback.message, render_settings(user), settings_kb())


@router.message(StateFilter(ProfileStates.waiting_timezone), PLAIN_TEXT)
async def receive_timezone(message: Message, state: FSMContext, user_service: UserService) -> None:
    if message.from_user is None or message.text is None:
        return
    tz_name = message.text.strip()
    try:
        await user_service.set_timezone(message.from_user.id, tz_name)
    except InvalidTimezoneError:
        await message.answer(
            "Такого пояса нет. Пример правильного формата: <code>Europe/Moscow</code>. "
            "Попробуй ещё раз или нажми «Отмена».",
            reply_markup=cancel_kb(),
        )
        return
    await state.clear()
    await message.answer(
        f"Часовой пояс сохранён: <b>{escape(tz_name)}</b> ✅", reply_markup=main_menu_kb()
    )
