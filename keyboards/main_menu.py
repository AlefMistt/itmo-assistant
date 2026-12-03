from aiogram.types import ReplyKeyboardMarkup
from aiogram.utils.keyboard import ReplyKeyboardBuilder

BTN_SCHEDULE = "📅 Расписание"
BTN_DEADLINES = "⏰ Дедлайны"
BTN_ADD_TASK = "➕ Добавить задание"
BTN_DONE = "✅ Выполненные"
BTN_SETTINGS = "⚙️ Настройки"

MENU_BUTTONS = {BTN_SCHEDULE, BTN_DEADLINES, BTN_ADD_TASK, BTN_DONE, BTN_SETTINGS}


def main_menu_kb() -> ReplyKeyboardMarkup:
    builder = ReplyKeyboardBuilder()
    builder.button(text=BTN_SCHEDULE)
    builder.button(text=BTN_DEADLINES)
    builder.button(text=BTN_ADD_TASK)
    builder.button(text=BTN_DONE)
    builder.button(text=BTN_SETTINGS)
    builder.adjust(2, 2, 1)
    return builder.as_markup(resize_keyboard=True)
