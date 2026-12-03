"""Загрузка конфигурации из переменных окружения / файла .env."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent


@dataclass(frozen=True, slots=True)
class Settings:
    bot_token: str
    database_path: Path
    log_level: str = "INFO"


def load_settings() -> Settings:
    load_dotenv(BASE_DIR / ".env")

    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError(
            "Не задан BOT_TOKEN. Создайте файл .env рядом с main.py "
            "(образец — .env.example) и впишите токен от @BotFather."
        )

    db_path = Path(os.getenv("DATABASE_PATH", "data/itmo_assistant.db"))
    if not db_path.is_absolute():
        db_path = BASE_DIR / db_path

    return Settings(
        bot_token=token,
        database_path=db_path,
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
    )
