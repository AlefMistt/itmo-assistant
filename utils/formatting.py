"""Преобразование заданий в текст для Telegram (HTML). Чистые функции, легко тестируются."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from enum import Enum
from html import escape
from zoneinfo import ZoneInfo

from database.models import PRIORITY_HIGH, PRIORITY_LOW, Deadline

URGENT_THRESHOLD = timedelta(days=1)   # меньше суток — 🔴
SOON_THRESHOLD = timedelta(days=3)     # меньше трёх суток — 🟡, дальше — 🟢

PRIORITY_TITLES = {PRIORITY_HIGH: "❗ Высокий", 2: "Обычный", PRIORITY_LOW: "Низкий"}
_WEEKDAYS = ("пн", "вт", "ср", "чт", "пт", "сб", "вс")
_DAYS = ("день", "дня", "дней")
_HOURS = ("час", "часа", "часов")
_MINUTES = ("минута", "минуты", "минут")


class Urgency(Enum):
    DONE = "✅"
    OVERDUE = "⚫"
    URGENT = "🔴"
    SOON = "🟡"
    LATER = "🟢"


def plural(n: int, forms: tuple[str, str, str]) -> str:
    """Склонение по числу: plural(2, ('день','дня','дней')) -> 'дня'."""
    n_abs = abs(n) % 100
    if 11 <= n_abs <= 14:
        return forms[2]
    last = n_abs % 10
    if last == 1:
        return forms[0]
    if 2 <= last <= 4:
        return forms[1]
    return forms[2]


def format_timedelta(delta: timedelta) -> str:
    """Промежуток времени по-русски: '2 дня', '8 часов', '15 минут'."""
    seconds = abs(int(delta.total_seconds()))
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes = rest // 60
    if days:
        text = f"{days} {plural(days, _DAYS)}"
        if days < 3 and hours:
            text += f" {hours} ч"
        return text
    if hours:
        return f"{hours} {plural(hours, _HOURS)}"
    if minutes:
        return f"{minutes} {plural(minutes, _MINUTES)}"
    return "меньше минуты"


def get_urgency(deadline: Deadline, now: datetime) -> Urgency:
    if deadline.is_done:
        return Urgency.DONE
    remaining = deadline.due_at - now
    if remaining <= timedelta(0):
        return Urgency.OVERDUE
    if remaining < URGENT_THRESHOLD:
        return Urgency.URGENT
    if remaining < SOON_THRESHOLD:
        return Urgency.SOON
    return Urgency.LATER


def format_local(dt: datetime, tz_name: str, with_weekday: bool = False) -> str:
    local = dt.astimezone(ZoneInfo(tz_name))
    text = local.strftime("%d.%m.%Y %H:%M")
    return f"{_WEEKDAYS[local.weekday()]}, {text}" if with_weekday else text


def remaining_text(deadline: Deadline, now: datetime) -> str:
    urgency = get_urgency(deadline, now)
    if urgency is Urgency.DONE:
        return "Выполнено"
    delta = deadline.due_at - now
    if urgency is Urgency.OVERDUE:
        return f"Просрочено на {format_timedelta(delta)}"
    return f"До сдачи: {format_timedelta(delta)}"


def list_item_label(deadline: Deadline, number: int, now: datetime) -> str:
    """Короткая подпись для кнопки списка."""
    emoji = get_urgency(deadline, now).value
    title = deadline.title if len(deadline.title) <= 28 else deadline.title[:27] + "…"
    return f"{number}. {emoji} {title}"


def render_list(
    items: Sequence[Deadline],
    total: int,
    page: int,
    pages: int,
    page_size: int,
    now: datetime,
    tz_name: str,
    done: bool,
) -> str:
    title = "✅ <b>Выполненные задания</b>" if done else "⏰ <b>Активные дедлайны</b>"
    header = f"{title} ({total})"
    if pages > 1:
        header += f" — стр. {page + 1}/{pages}"
    if not items:
        empty = (
            "Выполненных заданий пока нет."
            if done
            else "Активных заданий нет 🎉\nДобавить: «➕ Добавить задание»."
        )
        return f"{header}\n\n{empty}"

    lines = [header, ""]
    for index, item in enumerate(items, start=page * page_size + 1):
        emoji = get_urgency(item, now).value
        mark = " ❗" if item.priority == PRIORITY_HIGH and not item.is_done else ""
        lines.append(f"{index}. {emoji} <b>{escape(item.subject)}</b> — {escape(item.title)}{mark}")
        lines.append(f"    {remaining_text(item, now)} · {format_local(item.due_at, tz_name)}")
    lines.append("")
    lines.append("Нажми на задание ниже, чтобы открыть его.")
    return "\n".join(lines)


def render_card(deadline: Deadline, now: datetime, tz_name: str) -> str:
    emoji = get_urgency(deadline, now).value
    lines = [f"{emoji} <b>{escape(deadline.subject)}</b>", escape(deadline.title)]
    if deadline.description:
        lines += ["", escape(deadline.description)]
    lines.append("")
    lines.append(f"📅 Срок: {format_local(deadline.due_at, tz_name, with_weekday=True)} ({escape(tz_name)})")
    if deadline.is_done and deadline.completed_at:
        lines.append(f"✅ Выполнено: {format_local(deadline.completed_at, tz_name)}")
    else:
        lines.append(f"⏳ {remaining_text(deadline, now)}")
    lines.append(f"Приоритет: {PRIORITY_TITLES.get(deadline.priority, '—')}")
    if not deadline.is_done and not deadline.reminders_enabled:
        lines.append("🔕 Напоминания по этому заданию выключены")
    if deadline.url:
        lines.append(f'🔗 <a href="{escape(deadline.url, quote=True)}">Ссылка на задание</a>')
    return "\n".join(lines)


def format_offset(minutes: int) -> str:
    """Интервал напоминания: 10080 -> '7 дней', 120 -> '2 часа', 30 -> '30 минут'."""
    if minutes % 1440 == 0:
        days = minutes // 1440
        return f"{days} {plural(days, _DAYS)}"
    if minutes % 60 == 0:
        hours = minutes // 60
        return f"{hours} {plural(hours, _HOURS)}"
    return f"{minutes} {plural(minutes, _MINUTES)}"


def render_reminder(deadline: Deadline, now: datetime, tz_name: str) -> str:
    """Текст уведомления. Остаток считается от момента отправки, а не от интервала:
    если бот был выключен, пользователь увидит реальное оставшееся время."""
    emoji = get_urgency(deadline, now).value
    lines = [
        f"⏰ <b>Приближается дедлайн!</b> {emoji}",
        "",
        f"Предмет: {escape(deadline.subject)}",
        f"Задание: {escape(deadline.title)}",
        f"Осталось: <b>{format_timedelta(deadline.due_at - now)}</b>",
        f"Срок: {format_local(deadline.due_at, tz_name, with_weekday=True)} ({escape(tz_name)})",
    ]
    return "\n".join(lines)
