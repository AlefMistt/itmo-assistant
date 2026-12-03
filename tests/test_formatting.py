from datetime import datetime, timedelta, timezone

import pytest

from database.models import Deadline
from utils.formatting import (
    Urgency,
    format_timedelta,
    get_urgency,
    plural,
    remaining_text,
    render_card,
    render_list,
)

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def make(due_delta, status="active", **kw):
    data = dict(
        id=1, owner_id=1, group_id=None, subject="Программирование", title="Лаба №5",
        description=None, due_at=NOW + due_delta, url=None, priority=2,
        status=status, completed_at=None,
    )
    data.update(kw)
    return Deadline(**data)


@pytest.mark.parametrize("n, word", [
    (1, "день"), (2, "дня"), (4, "дня"), (5, "дней"), (11, "дней"),
    (12, "дней"), (21, "день"), (22, "дня"), (100, "дней"),
])
def test_plural_days(n, word):
    assert plural(n, ("день", "дня", "дней")) == word


@pytest.mark.parametrize("delta, text", [
    (timedelta(hours=8), "8 часов"),
    (timedelta(hours=1), "1 час"),
    (timedelta(days=2), "2 дня"),
    (timedelta(days=1, hours=5), "1 день 5 ч"),
    (timedelta(days=6, hours=5), "6 дней"),
    (timedelta(minutes=15), "15 минут"),
    (timedelta(seconds=20), "меньше минуты"),
])
def test_format_timedelta(delta, text):
    assert format_timedelta(delta) == text


@pytest.mark.parametrize("delta, urgency", [
    (timedelta(hours=-1), Urgency.OVERDUE),
    (timedelta(0), Urgency.OVERDUE),
    (timedelta(hours=8), Urgency.URGENT),
    (timedelta(hours=23, minutes=59), Urgency.URGENT),
    (timedelta(days=1), Urgency.SOON),
    (timedelta(days=2), Urgency.SOON),
    (timedelta(days=3), Urgency.LATER),
    (timedelta(days=6), Urgency.LATER),
])
def test_urgency_thresholds(delta, urgency):
    assert get_urgency(make(delta), NOW) is urgency


def test_done_has_priority_over_overdue():
    assert get_urgency(make(timedelta(days=-5), status="done"), NOW) is Urgency.DONE


def test_remaining_text():
    assert remaining_text(make(timedelta(hours=8)), NOW) == "До сдачи: 8 часов"
    assert remaining_text(make(timedelta(hours=-3)), NOW) == "Просрочено на 3 часа"


def test_card_escapes_html_and_shows_link():
    d = make(timedelta(days=2), title="<b>x</b> & y", url="https://a.ru/?q=1&r=2")
    card = render_card(d, NOW, "Europe/Moscow")
    assert "&lt;b&gt;x&lt;/b&gt; &amp; y" in card
    assert 'href="https://a.ru/?q=1&amp;r=2"' in card
    assert "🟡" in card


def test_list_empty_and_filled():
    empty = render_list([], 0, 0, 1, 5, NOW, "Europe/Moscow", done=False)
    assert "Активных заданий нет" in empty
    text = render_list([make(timedelta(hours=8))], 1, 0, 1, 5, NOW, "Europe/Moscow", done=False)
    assert "1. 🔴 <b>Программирование</b> — Лаба №5" in text
    assert "До сдачи: 8 часов" in text


def test_format_offset():
    from utils.formatting import format_offset
    assert [format_offset(m) for m in (10080, 4320, 1440, 720, 120, 60, 30)] == [
        "7 дней", "3 дня", "1 день", "12 часов", "2 часа", "1 час", "30 минут"]


def test_render_reminder_uses_real_remaining_time():
    from utils.formatting import render_reminder
    text = render_reminder(make(timedelta(hours=2), title="Лаба <5>"), NOW, "Europe/Moscow")
    assert "Приближается дедлайн" in text and "Лаба &lt;5&gt;" in text
    assert "Осталось: <b>2 часа</b>" in text and "Europe/Moscow" in text


def test_card_shows_muted_reminders():
    muted = make(timedelta(days=2), reminders_enabled=False)
    assert "🔕" in render_card(muted, NOW, "Europe/Moscow")
    assert "🔕" not in render_card(make(timedelta(days=2)), NOW, "Europe/Moscow")
