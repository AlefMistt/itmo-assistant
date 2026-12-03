"""Чистые функции проверки ввода (без зависимостей от Telegram и БД)."""
from __future__ import annotations

import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DEFAULT_TIMEZONE = "Europe/Moscow"

# Формат номера группы намеренно мягкий: латиница, цифры, дефис, точка.
# Строгий формат добавим, когда проверим реальные данные источника расписания.
_GROUP_RE = re.compile(r"^[A-Z][A-Z0-9.\-]{2,19}$")


def normalize_group(raw: str) -> str | None:
    """Возвращает номер группы в верхнем регистре или None, если ввод некорректен."""
    value = raw.strip().upper()
    return value if _GROUP_RE.fullmatch(value) else None


def is_valid_timezone(name: str) -> bool:
    try:
        ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return False
    return True
