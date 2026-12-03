"""Кнопки главного меню, которые пока не реализованы (заглушки)."""
from __future__ import annotations

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from keyboards.main_menu import BTN_SCHEDULE

router = Router(name="menu")


@router.message(F.text == BTN_SCHEDULE)
async def schedule_stub(message: Message, state: FSMContext) -> None:
    # Нажатие кнопки меню посреди диалога прерывает его.
    await state.clear()
    await message.answer("🚧 Расписание появится на этапе 4.")
