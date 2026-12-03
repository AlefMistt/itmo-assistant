"""Структуры данных (аналог struct в C++): простые контейнеры без логики."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

STATUS_ACTIVE = "active"
STATUS_DONE = "done"

KIND_OFFSET = "offset"
KIND_SNOOZE = "snooze"

PRIORITY_HIGH = 1
PRIORITY_NORMAL = 2
PRIORITY_LOW = 3


@dataclass(frozen=True, slots=True)
class User:
    id: int                   # внутренний id (на него будут ссылаться все остальные таблицы)
    telegram_id: int          # id в Telegram — только для общения с Telegram
    username: str | None
    first_name: str | None
    group_number: str | None
    timezone: str


@dataclass(frozen=True, slots=True)
class Deadline:
    """Задание глазами конкретного пользователя (общие поля + его личный статус)."""

    id: int
    owner_id: int
    group_id: int | None
    subject: str
    title: str
    description: str | None
    due_at: datetime              # всегда UTC (aware)
    url: str | None
    priority: int
    status: str                   # STATUS_ACTIVE / STATUS_DONE — статус именно этого пользователя
    completed_at: datetime | None
    reminders_enabled: bool = True   # личный выключатель напоминаний по этому заданию

    @property
    def is_done(self) -> bool:
        return self.status == STATUS_DONE


# Интервалы напоминаний (в минутах до срока), которые можно выбрать в настройках.
OFFSET_PRESETS: tuple[int, ...] = (10080, 4320, 1440, 720, 360, 120, 60, 30)
DEFAULT_OFFSETS: tuple[int, ...] = (10080, 4320, 1440, 120)


@dataclass(frozen=True, slots=True)
class UserSettings:
    offsets_minutes: tuple[int, ...]   # по убыванию
    reminders_enabled: bool


@dataclass(frozen=True, slots=True)
class Participation:
    """«Пользователь участвует в задании»: нужна для (пере)планирования напоминаний."""

    user_id: int
    deadline_id: int
    due_at: datetime


@dataclass(frozen=True, slots=True)
class ReminderRow:
    id: int
    deadline_id: int
    user_id: int
    kind: str
    offset_minutes: int
    remind_at: datetime
    status: str
    attempts: int


@dataclass(frozen=True, slots=True)
class DueReminder:
    """Созревшее напоминание вместе со всем, что нужно для решения «отправлять ли»."""

    reminder_id: int
    deadline_id: int
    user_id: int
    kind: str
    offset_minutes: int
    remind_at: datetime
    attempts: int
    next_attempt_at: datetime | None
    deadline: Deadline
    telegram_id: int
    timezone: str
    user_enabled: bool            # глобальный выключатель напоминаний пользователя
