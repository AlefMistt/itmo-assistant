from datetime import datetime, timezone

import pytest

from utils.datetime_utils import end_of_day, from_db, parse_user_datetime, to_db

TZ = "Europe/Moscow"
# 3 декабря 2026, 12:00 UTC = 15:00 по Москве
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def msk(day, month, year, hour, minute):
    """Ожидаемое значение: московское время -> UTC (МСК = UTC+3)."""
    return datetime(year, month, day, hour - 3, minute, tzinfo=timezone.utc)


@pytest.mark.parametrize("text, expected", [
    ("10.12.2026 18:00", msk(10, 12, 2026, 18, 0)),
    ("10.12.2026", msk(10, 12, 2026, 23, 59)),
    ("10.12.26 9:05", msk(10, 12, 2026, 9, 5)),
    ("10.12 18:00", msk(10, 12, 2026, 18, 0)),
    ("  10.12,   18:00 ", msk(10, 12, 2026, 18, 0)),
    ("сегодня", msk(3, 12, 2026, 23, 59)),
    ("Завтра 12:00", msk(4, 12, 2026, 12, 0)),
    ("послезавтра", msk(5, 12, 2026, 23, 59)),
    # без года и дата давно прошла -> следующий год
    ("10.01", msk(10, 1, 2027, 23, 59)),
])
def test_parse_ok(text, expected):
    assert parse_user_datetime(text, TZ, NOW) == expected


def test_parse_recent_past_without_year_is_not_shifted():
    # 1 декабря — это прошлое (опечатка), а не 1 декабря 2027
    assert parse_user_datetime("01.12", TZ, NOW) == msk(1, 12, 2026, 23, 59)


@pytest.mark.parametrize("text", ["", "abc", "31.02.2026", "10.13.2026", "10.12 25:00",
                                   "10.12 18:60", "послепослезавтра", "2026-12-10"])
def test_parse_rejects(text):
    with pytest.raises(ValueError):
        parse_user_datetime(text, TZ, NOW)


def test_end_of_day():
    assert end_of_day(TZ, NOW, 0) == msk(3, 12, 2026, 23, 59)
    assert end_of_day(TZ, NOW, 7) == msk(10, 12, 2026, 23, 59)


def test_db_roundtrip():
    assert from_db(to_db(NOW)) == NOW
    assert to_db(NOW) == "2026-12-03T12:00:00Z"
