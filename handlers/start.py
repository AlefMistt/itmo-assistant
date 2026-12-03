"""/start, /cancel и общие кнопки «Пропустить» / «Отмена»."""
from __future__ import annotations

import logging
from html import escape

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from keyboards.main_menu import main_menu_kb
from keyboards.settings import CB_CANCEL, CB_SKIP, skip_group_kb
from services.user_service import UserService
from states.profile_states import ProfileStates

logger = logging.getLogger(__name__)
router = Router(name="start")


@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext, user_service: UserService) -> None:
    tg_user = message.from_user
    if tg_user is None:  # сообщения от каналов и т.п.
        return

    await state.clear()
    user, is_new = await user_service.register(
        tg_user.id, tg_user.username, tg_user.first_name
    )
    name = escape(tg_user.first_name or "студент")

    if is_new or not user.group_number:
        greeting = f"👋 Привет, {name}! Я <b>ITMO Assistant</b> — помогу не терять дедлайны."
        await message.answer(greeting, reply_markup=main_menu_kb())
        await message.answer(
            "Напиши номер своей учебной группы, например <code>M3100</code> "
            "(латиницей), или нажми «Пропустить».\n"
            "Часовой пояс по умолчанию — Москва; изменить можно в настройках.",
            reply_markup=skip_group_kb(),
        )
        await state.set_state(ProfileStates.waiting_group)
    else:
        await message.answer(
            f"С возвращением, {name}! Твоя группа: <b>{escape(user.group_number)}</b>.",
            reply_markup=main_menu_kb(),
        )


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    if await state.get_state() is None:
        await message.answer("Отменять нечего.", reply_markup=main_menu_kb())
        return
    await state.clear()
    await message.answer("Действие отменено.", reply_markup=main_menu_kb())


@router.callback_query(F.data == CB_CANCEL)
async def cb_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("Отменено")
    if isinstance(callback.message, Message):
        await callback.message.answer("Действие отменено.", reply_markup=main_menu_kb())


@router.callback_query(F.data == CB_SKIP)
async def cb_skip(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer(
            "Хорошо, группу можно указать позже в «⚙️ Настройки».",
            reply_markup=main_menu_kb(),
        )
