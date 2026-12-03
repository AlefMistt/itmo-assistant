from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

CB_SKIP = "reg:skip"
CB_CANCEL = "cancel"
CB_SET_GROUP = "settings:group"
CB_SET_TZ = "settings:tz"
CB_TZ_PREFIX = "tz:"
CB_TZ_MANUAL = "tz:manual"

TIMEZONE_PRESETS: list[tuple[str, str]] = [
    ("Москва (UTC+3)", "Europe/Moscow"),
    ("Калининград (UTC+2)", "Europe/Kaliningrad"),
    ("Екатеринбург (UTC+5)", "Asia/Yekaterinburg"),
    ("Новосибирск (UTC+7)", "Asia/Novosibirsk"),
    ("Владивосток (UTC+10)", "Asia/Vladivostok"),
]


def skip_group_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Пропустить", callback_data=CB_SKIP)
    return builder.as_markup()


def cancel_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="Отмена", callback_data=CB_CANCEL)
    return builder.as_markup()


def settings_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.button(text="👥 Изменить группу", callback_data=CB_SET_GROUP)
    builder.button(text="🕒 Часовой пояс", callback_data=CB_SET_TZ)
    builder.button(text="🔔 Напоминания", callback_data="settings:reminders")
    builder.adjust(1)
    return builder.as_markup()


def timezone_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for title, tz_name in TIMEZONE_PRESETS:
        builder.button(text=title, callback_data=f"{CB_TZ_PREFIX}{tz_name}")
    builder.button(text="Ввести вручную", callback_data=CB_TZ_MANUAL)
    builder.button(text="Отмена", callback_data=CB_CANCEL)
    builder.adjust(1)
    return builder.as_markup()
