"""Бизнес-логика пользователей. Ничего не знает про aiogram: на вход — простые типы."""
from __future__ import annotations

from database.models import User
from database.repositories.user_repository import UserRepository
from utils.validators import is_valid_timezone, normalize_group


class InvalidGroupError(ValueError):
    pass


class InvalidTimezoneError(ValueError):
    pass


class UserService:
    def __init__(self, repo: UserRepository) -> None:
        self._repo = repo

    async def register(
        self, telegram_id: int, username: str | None, first_name: str | None
    ) -> tuple[User, bool]:
        return await self._repo.upsert(telegram_id, username, first_name)

    async def get(self, telegram_id: int) -> User | None:
        return await self._repo.get_by_telegram_id(telegram_id)

    async def set_group(self, telegram_id: int, raw_group: str) -> str:
        group = normalize_group(raw_group)
        if group is None:
            raise InvalidGroupError(raw_group)
        await self._repo.set_group(telegram_id, group)
        return group

    async def set_timezone(self, telegram_id: int, tz_name: str) -> None:
        if not is_valid_timezone(tz_name):
            raise InvalidTimezoneError(tz_name)
        await self._repo.set_timezone(telegram_id, tz_name)
