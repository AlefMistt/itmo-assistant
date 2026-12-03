# ITMO Assistant

Telegram-бот для студентов ИТМО: расписание, дедлайны, напоминания.

Статус: готовы этапы 1 (каркас), 2 (дедлайны), 3 (напоминания). Подробности — `PROJECT_STATUS.md`, `CHANGELOG.md`, `docs/reports/`.

## Запуск
1. `python -m venv .venv` и активировать окружение (PyCharm делает это сам).
2. `pip install -r requirements.txt`
3. Скопировать `.env.example` в `.env` и вписать `BOT_TOKEN`.
4. `python main.py`

## Тесты
`pytest`

## Структура
- `handlers/` — реакция на сообщения и кнопки (без бизнес-логики)
- `services/` — бизнес-логика (валидация, права, статусы)
- `database/` — соединение, миграции, репозитории (весь SQL)
- `keyboards/`, `states/` — интерфейс и диалоги Telegram
- `utils/` — даты, форматирование, проверки (чистые функции)

## Диагностика
`python scripts/show_reminders.py` — показывает очередь напоминаний из базы (только чтение).
