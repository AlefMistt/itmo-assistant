"""Точка входа: собирает зависимости и запускает long polling."""
from __future__ import annotations

import asyncio
import contextlib
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from config import load_settings
from database.database import Database
from database.repositories.deadline_repository import DeadlineRepository
from database.repositories.reminder_repository import ReminderRepository
from database.repositories.settings_repository import SettingsRepository
from database.repositories.user_repository import UserRepository
from handlers import deadlines, menu, reminders, settings, start
from integrations.telegram_notifier import TelegramNotifier
from services.deadline_service import DeadlineService
from services.reminder_service import ReminderService
from services.user_service import UserService


async def main() -> None:
    config = load_settings()
    logging.basicConfig(
        level=config.log_level,
        format="%(asctime)s %(levelname)-8s %(name)s: %(message)s",
    )
    logger = logging.getLogger("itmo_assistant")

    db = Database(config.database_path)
    await db.connect()

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True),
    )
    dp = Dispatcher()  # FSM-состояния пока хранятся в памяти (теряются при перезапуске)

    # «Внедрение зависимостей»: всё, что положено сюда, aiogram подставит
    # в обработчики по имени параметра (например, user_service: UserService).
    deadline_repo = DeadlineRepository(db)
    reminder_service = ReminderService(
        ReminderRepository(db),
        SettingsRepository(db),
        deadline_repo,
        TelegramNotifier(bot),
    )
    dp.workflow_data.update(
        user_service=UserService(UserRepository(db)),
        deadline_service=DeadlineService(deadline_repo, reminders=reminder_service),
        reminder_service=reminder_service,
    )

    # Порядок важен: сначала команды, потом заглушки меню, затем разделы.
    dp.include_router(start.router)
    dp.include_router(menu.router)
    dp.include_router(deadlines.router)
    dp.include_router(reminders.router)
    dp.include_router(settings.router)

    scheduler_task: asyncio.Task[None] | None = None
    try:
        # Сверка при старте: создаёт недостающие напоминания. Просроченные, но
        # неотправленные (бот был выключен) остаются в БД и уйдут в первом же проходе.
        await reminder_service.reconcile()
        scheduler_task = asyncio.create_task(reminder_service.run_forever(), name="reminders")

        me = await bot.get_me()
        logger.info("Бот запущен: @%s", me.username)
        await dp.start_polling(bot)
    finally:
        if scheduler_task is not None:
            scheduler_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await scheduler_task
        await bot.session.close()
        await db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.getLogger("itmo_assistant").info("Бот остановлен")
