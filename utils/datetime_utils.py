"""Работа со временем. Правило проекта: в БД время хранится в UTC (ISO 8601)."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

DB_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
DEFAULT_HOUR, DEFAULT_MINUTE = 23, 59

_RELATIVE_DAYS = {"сегодня": 0, "завтра": 1, "послезавтра": 2}
_RELATIVE_RE = re.compile(r"^(сегодня|завтра|послезавтра)(?:\s+(\d{1,2}):(\d{2}))?$")
_DATE_RE = re.compile(
    r"^(\d{1,2})\.(\d{1,2})(?:\.(\d{4}|\d{2}))?(?:\s+(\d{1,2}):(\d{2}))?$"
)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_db(dt: datetime) -> str:
    """aware datetime -> строка UTC для хранения в SQLite."""
    return dt.astimezone(timezone.utc).strftime(DB_FORMAT)


def from_db(value: str) -> datetime:
    """Строка из SQLite -> aware datetime в UTC."""
    return datetime.strptime(value, DB_FORMAT).replace(tzinfo=timezone.utc)


def local_time_str(tz_name: str) -> str:
    """Текущее время в часовом поясе пользователя, например '14:35'."""
    return datetime.now(ZoneInfo(tz_name)).strftime("%H:%M")


def _combine(
    year: int, month: int, day: int, hour: int, minute: int, tz: ZoneInfo
) -> datetime:
    # datetime() сам бросает ValueError на 31.02, 25:00 и т.п.
    return datetime(year, month, day, hour, minute, tzinfo=tz).astimezone(timezone.utc)


def _time_or_default(hour_raw: str | None, minute_raw: str | None) -> tuple[int, int]:
    if hour_raw is None or minute_raw is None:
        return DEFAULT_HOUR, DEFAULT_MINUTE
    return int(hour_raw), int(minute_raw)


def parse_user_datetime(text: str, tz_name: str, now: datetime) -> datetime:
    """Разбирает дату, введённую пользователем, в часовом поясе tz_name.

    Поддерживаемые форматы (время по умолчанию 23:59):
      10.12.2026 18:00 | 10.12.26 | 10.12 18:00 | 10.12
      сегодня | завтра 12:00 | послезавтра
    Возвращает aware datetime в UTC. Бросает ValueError, если формат не распознан.
    Проверку «дата в будущем» делает вызывающий код.
    """
    tz = ZoneInfo(tz_name)
    local_now = now.astimezone(tz)
    cleaned = " ".join(text.lower().replace(",", " ").split())

    match = _RELATIVE_RE.match(cleaned)
    if match:
        day = local_now.date() + timedelta(days=_RELATIVE_DAYS[match.group(1)])
        hour, minute = _time_or_default(match.group(2), match.group(3))
        return _combine(day.year, day.month, day.day, hour, minute, tz)

    match = _DATE_RE.match(cleaned)
    if not match:
        raise ValueError(f"unrecognized date: {text!r}")

    day_s, month_s, year_s, hour_s, minute_s = match.groups()
    day, month = int(day_s), int(month_s)
    hour, minute = _time_or_default(hour_s, minute_s)

    if year_s is not None:
        year = int(year_s) + (2000 if len(year_s) == 2 else 0)
        return _combine(year, month, day, hour, minute, tz)

    result = _combine(local_now.year, month, day, hour, minute, tz)
    # «10.01» в декабре — это явно январь следующего года. Но если дата прошла
    # совсем недавно, считаем это опечаткой и не переносим на год вперёд.
    if result < now - timedelta(days=30):
        result = _combine(local_now.year + 1, month, day, hour, minute, tz)
    return result


def end_of_day(tz_name: str, now: datetime, days_ahead: int) -> datetime:
    """23:59 по локальному времени через days_ahead дней (UTC aware)."""
    tz = ZoneInfo(tz_name)
    day = now.astimezone(tz).date() + timedelta(days=days_ahead)
    return _combine(day.year, day.month, day.day, DEFAULT_HOUR, DEFAULT_MINUTE, tz)
