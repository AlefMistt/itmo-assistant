"""Раздел «Дедлайны»: список, карточка, создание (FSM), редактирование, удаление.

Обработчик только принимает действие пользователя, вызывает DeadlineService
и рисует ответ. Правила (валидация, права, статусы) живут в сервисе.
"""
from __future__ import annotations

import logging
from html import escape

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from database.models import STATUS_ACTIVE, STATUS_DONE, Deadline, User
from handlers.common import PLAIN_TEXT, safe_edit
from keyboards.deadlines import (
    CLEARABLE_FIELDS,
    EDIT_FIELDS,
    PAGE_SIZE,
    VIEW_ACTIVE,
    VIEW_DONE,
    CrCb,
    DlCb,
    card_kb,
    confirm_delete_kb,
    create_priority_kb,
    due_kb,
    edit_fields_kb,
    edit_priority_kb,
    edit_text_kb,
    list_kb,
    skip_kb,
    subject_kb,
)
from keyboards.main_menu import BTN_ADD_TASK, BTN_DEADLINES, BTN_DONE
from keyboards.settings import cancel_kb
from services.deadline_service import (
    DATE_HINT,
    DeadlineNotFoundError,
    DeadlineService,
    DeadlineValidationError,
    PermissionDeniedError,
    validate_description,
    validate_subject,
    validate_title,
    validate_url,
)
from services.user_service import UserService
from states.deadline_states import CreateDeadline, EditDeadline
from utils.datetime_utils import from_db, to_db
from utils.formatting import format_local, render_card, render_list

logger = logging.getLogger(__name__)
router = Router(name="deadlines")

NEED_START = "Сначала отправь /start."
GONE = "Задание не найдено — возможно, оно уже удалено."
FIELD_PROMPTS = {
    "subject": "Введи новый <b>предмет</b>:",
    "title": "Введи новое <b>название</b>:",
    "description": "Введи новое <b>описание</b> (до 1000 символов):",
    "due_at": "Введи новый <b>срок сдачи</b>.\n\n" + DATE_HINT,
    "url": "Пришли новую <b>ссылку</b> на задание:",
}


# ---------- вспомогательные функции ----------

async def _list_screen(
    svc: DeadlineService, user: User, view: str, page: int
) -> tuple[str, InlineKeyboardMarkup]:
    status = STATUS_DONE if view == VIEW_DONE else STATUS_ACTIVE
    result = await svc.list_page(user, status, page, PAGE_SIZE)
    now = svc.now()
    text = render_list(
        result.items, result.total, result.page, result.pages, PAGE_SIZE,
        now, user.timezone, done=view == VIEW_DONE,
    )
    return text, list_kb(result, view, now)


def _card_screen(
    svc: DeadlineService, user: User, deadline: Deadline, view: str, page: int
) -> tuple[str, InlineKeyboardMarkup]:
    text = render_card(deadline, svc.now(), user.timezone)
    return text, card_kb(deadline, view, page, svc.can_edit(deadline, user))


async def _callback_context(
    callback: CallbackQuery, user_service: UserService
) -> tuple[User, Message] | None:
    """Пользователь + сообщение, к которому прикреплена кнопка (или None с ответом)."""
    user = await user_service.get(callback.from_user.id)
    if user is None:
        await callback.answer(NEED_START, show_alert=True)
        return None
    if not isinstance(callback.message, Message):
        await callback.answer()
        return None
    return user, callback.message


async def _show_list(
    message: Message, svc: DeadlineService, user: User, view: str, page: int
) -> None:
    text, markup = await _list_screen(svc, user, view, page)
    await safe_edit(message, text, markup)


# ---------- кнопки главного меню ----------

@router.message(F.text == BTN_DEADLINES)
@router.message(F.text == BTN_DONE)
async def open_list(
    message: Message, state: FSMContext, user_service: UserService, deadline_service: DeadlineService
) -> None:
    await state.clear()
    if message.from_user is None:
        return
    user = await user_service.get(message.from_user.id)
    if user is None:
        await message.answer(NEED_START)
        return
    view = VIEW_DONE if message.text == BTN_DONE else VIEW_ACTIVE
    text, markup = await _list_screen(deadline_service, user, view, 0)
    await message.answer(text, reply_markup=markup)


# ---------- навигация: список / карточка ----------

@router.callback_query(DlCb.filter(F.action == "noop"))
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer()


@router.callback_query(DlCb.filter(F.action == "list"))
async def cb_list(
    callback: CallbackQuery, callback_data: DlCb,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    ctx = await _callback_context(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    await callback.answer()
    await _show_list(message, deadline_service, user, callback_data.view, callback_data.page)


@router.callback_query(DlCb.filter(F.action == "open"))
async def cb_open(
    callback: CallbackQuery, callback_data: DlCb,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    ctx = await _callback_context(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    deadline = await deadline_service.get(user, callback_data.id)
    if deadline is None:
        await callback.answer(GONE, show_alert=True)
        await _show_list(message, deadline_service, user, callback_data.view, callback_data.page)
        return
    await callback.answer()
    text, markup = _card_screen(deadline_service, user, deadline, callback_data.view, callback_data.page)
    await safe_edit(message, text, markup)


# ---------- выполнено / вернуть / удалить ----------

@router.callback_query(DlCb.filter(F.action.in_({"done", "undo"})))
async def cb_toggle_done(
    callback: CallbackQuery, callback_data: DlCb,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    ctx = await _callback_context(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    make_done = callback_data.action == "done"
    changed = await deadline_service.set_done(user, callback_data.id, make_done)
    if changed:
        await callback.answer("Отмечено выполненным ✅" if make_done else "Возвращено в активные ↩️")
    else:
        # повторное нажатие или задание уже удалено — ничего страшного
        await callback.answer("Статус уже изменён или задание удалено.")
    await _show_list(message, deadline_service, user, callback_data.view, callback_data.page)


@router.callback_query(DlCb.filter(F.action.in_({"rem_on", "rem_off"})))
async def cb_toggle_reminders(
    callback: CallbackQuery, callback_data: DlCb,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    ctx = await _callback_context(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    enable = callback_data.action == "rem_on"
    await deadline_service.set_reminders_enabled(user, callback_data.id, enable)
    deadline = await deadline_service.get(user, callback_data.id)
    if deadline is None:
        await callback.answer(GONE, show_alert=True)
        await _show_list(message, deadline_service, user, callback_data.view, callback_data.page)
        return
    await callback.answer("Напоминания включены 🔔" if enable else "Напоминания выключены 🔕")
    text, markup = _card_screen(deadline_service, user, deadline, callback_data.view, callback_data.page)
    await safe_edit(message, text, markup)


@router.callback_query(DlCb.filter(F.action == "del"))
async def cb_delete_ask(
    callback: CallbackQuery, callback_data: DlCb,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    ctx = await _callback_context(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    deadline = await deadline_service.get(user, callback_data.id)
    if deadline is None:
        await callback.answer(GONE, show_alert=True)
        await _show_list(message, deadline_service, user, callback_data.view, callback_data.page)
        return
    await callback.answer()
    await safe_edit(
        message,
        f"🗑 Удалить задание <b>{escape(deadline.subject)}</b> — {escape(deadline.title)}?\n"
        "Это действие нельзя отменить.",
        confirm_delete_kb(deadline.id, callback_data.view, callback_data.page),
    )


@router.callback_query(DlCb.filter(F.action == "delok"))
async def cb_delete_confirm(
    callback: CallbackQuery, callback_data: DlCb,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    ctx = await _callback_context(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    deleted = await deadline_service.delete(user, callback_data.id)
    await callback.answer("Удалено 🗑" if deleted else "Задание уже удалено.")
    await _show_list(message, deadline_service, user, callback_data.view, callback_data.page)


# ---------- редактирование ----------

@router.callback_query(DlCb.filter(F.action == "edit"))
async def cb_edit_menu(
    callback: CallbackQuery, callback_data: DlCb,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    ctx = await _callback_context(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    deadline = await deadline_service.get(user, callback_data.id)
    if deadline is None or not deadline_service.can_edit(deadline, user):
        await callback.answer(GONE, show_alert=True)
        await _show_list(message, deadline_service, user, callback_data.view, callback_data.page)
        return
    await callback.answer()
    text = render_card(deadline, deadline_service.now(), user.timezone)
    await safe_edit(
        message, f"{text}\n\n✏️ <b>Что изменить?</b>",
        edit_fields_kb(deadline.id, callback_data.view, callback_data.page),
    )


@router.callback_query(DlCb.filter(F.action == "field"))
async def cb_edit_field(
    callback: CallbackQuery, callback_data: DlCb, state: FSMContext,
    user_service: UserService,
) -> None:
    ctx = await _callback_context(callback, user_service)
    if ctx is None:
        return
    _, message = ctx
    field = callback_data.field
    if field not in dict(EDIT_FIELDS):
        await callback.answer("Это поле нельзя изменить.", show_alert=True)
        return
    await callback.answer()
    view, page, did = callback_data.view, callback_data.page, callback_data.id
    if field == "priority":
        await safe_edit(message, "Выбери новый <b>приоритет</b>:", edit_priority_kb(did, view, page))
        return
    await state.set_state(EditDeadline.value)
    await state.update_data(edit_id=did, edit_field=field, edit_view=view, edit_page=page)
    await safe_edit(message, FIELD_PROMPTS[field], edit_text_kb(did, view, page, field))


async def _apply_edit(
    target: Message, state: FSMContext, user: User, svc: DeadlineService,
    deadline_id: int, field: str, raw: str | int | None, view: str, page: int,
) -> None:
    """Общий конец правки: сохранить и показать обновлённую карточку."""
    try:
        updated = await svc.update_field(user, deadline_id, field, raw)
    except DeadlineValidationError as exc:
        await target.answer(
            f"⚠️ {escape(str(exc))}\nПопробуй ещё раз или нажми «Отмена».",
            reply_markup=edit_text_kb(deadline_id, view, page, field),
        )
        return
    except (DeadlineNotFoundError, PermissionDeniedError):
        await state.clear()
        await target.answer("Задание не найдено или недоступно для изменения.")
        return
    await state.clear()
    text, markup = _card_screen(svc, user, updated, view, page)
    await target.answer(f"Сохранено ✅\n\n{text}", reply_markup=markup)


@router.message(StateFilter(EditDeadline.value), PLAIN_TEXT)
async def edit_receive_value(
    message: Message, state: FSMContext,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    if message.from_user is None or message.text is None:
        return
    user = await user_service.get(message.from_user.id)
    data = await state.get_data()
    if user is None or "edit_id" not in data:
        await state.clear()
        await message.answer(NEED_START)
        return
    await _apply_edit(
        message, state, user, deadline_service, data["edit_id"], data["edit_field"],
        message.text, data["edit_view"], data["edit_page"],
    )


@router.callback_query(DlCb.filter(F.action == "prio"))
async def cb_edit_priority(
    callback: CallbackQuery, callback_data: DlCb, state: FSMContext,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    ctx = await _callback_context(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    await callback.answer()
    await _apply_edit(
        message, state, user, deadline_service, callback_data.id, "priority",
        int(callback_data.field or 0), callback_data.view, callback_data.page,
    )


@router.callback_query(DlCb.filter(F.action == "clear"))
async def cb_edit_clear(
    callback: CallbackQuery, callback_data: DlCb, state: FSMContext,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    ctx = await _callback_context(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    if callback_data.field not in CLEARABLE_FIELDS:
        await callback.answer("Это поле нельзя очистить.", show_alert=True)
        return
    await callback.answer()
    await _apply_edit(
        message, state, user, deadline_service, callback_data.id, callback_data.field,
        None, callback_data.view, callback_data.page,
    )


# ---------- создание задания (FSM) ----------

@router.message(F.text == BTN_ADD_TASK)
async def create_start(
    message: Message, state: FSMContext,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    await state.clear()
    if message.from_user is None:
        return
    user = await user_service.get(message.from_user.id)
    if user is None:
        await message.answer(NEED_START)
        return
    subjects = await deadline_service.recent_subjects(user)
    await state.set_state(CreateDeadline.subject)
    await state.update_data(subjects=subjects, tz=user.timezone)
    hint = "Выбери из недавних или напиши название." if subjects else "Напиши название предмета."
    await message.answer(
        f"➕ <b>Новое задание</b>\nШаг 1/6. Для какого предмета? {hint}\n"
        "Отменить можно в любой момент: кнопка «Отмена» или /cancel.",
        reply_markup=subject_kb(subjects),
    )


async def _ask_title(message: Message, state: FSMContext) -> None:
    await state.set_state(CreateDeadline.title)
    await message.answer(
        "Шаг 2/6. Название задания, например «Лабораторная №5»:", reply_markup=cancel_kb()
    )


@router.message(StateFilter(CreateDeadline.subject), PLAIN_TEXT)
async def create_subject_text(message: Message, state: FSMContext) -> None:
    try:
        subject = validate_subject(message.text or "")
    except DeadlineValidationError as exc:
        await message.answer(f"⚠️ {escape(str(exc))}")
        return
    await state.update_data(subject=subject)
    await _ask_title(message, state)


@router.callback_query(CrCb.filter(F.action == "sub"), StateFilter(CreateDeadline.subject))
async def create_subject_pick(
    callback: CallbackQuery, callback_data: CrCb, state: FSMContext
) -> None:
    data = await state.get_data()
    subjects: list[str] = data.get("subjects", [])
    if not isinstance(callback.message, Message) or not 0 <= callback_data.value < len(subjects):
        await callback.answer("Не получилось выбрать, напиши предмет текстом.", show_alert=True)
        return
    await callback.answer()
    await state.update_data(subject=subjects[callback_data.value])
    await _ask_title(callback.message, state)


@router.message(StateFilter(CreateDeadline.title), PLAIN_TEXT)
async def create_title(message: Message, state: FSMContext) -> None:
    try:
        title = validate_title(message.text or "")
    except DeadlineValidationError as exc:
        await message.answer(f"⚠️ {escape(str(exc))}")
        return
    await state.update_data(title=title)
    await state.set_state(CreateDeadline.description)
    await message.answer(
        "Шаг 3/6. Описание (необязательно) — что именно нужно сделать:", reply_markup=skip_kb()
    )


async def _ask_due(message: Message, state: FSMContext, description: str | None) -> None:
    await state.update_data(description=description)
    await state.set_state(CreateDeadline.due)
    data = await state.get_data()
    await message.answer(
        f"Шаг 4/6. <b>Срок сдачи</b> (время — {escape(data['tz'])}).\n"
        f"Нажми кнопку (будет 23:59) или напиши дату.\n\n{DATE_HINT}",
        reply_markup=due_kb(),
    )


@router.message(StateFilter(CreateDeadline.description), PLAIN_TEXT)
async def create_description_text(message: Message, state: FSMContext) -> None:
    try:
        description = validate_description(message.text)
    except DeadlineValidationError as exc:
        await message.answer(f"⚠️ {escape(str(exc))}")
        return
    await _ask_due(message, state, description)


@router.callback_query(CrCb.filter(F.action == "skip"), StateFilter(CreateDeadline.description))
async def create_description_skip(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await _ask_due(callback.message, state, None)


async def _ask_url(message: Message, state: FSMContext, tz: str, due_iso: str) -> None:
    await state.update_data(due_iso=due_iso)
    await state.set_state(CreateDeadline.url)
    await message.answer(
        f"Срок: <b>{format_local(from_db(due_iso), tz, with_weekday=True)}</b> ✅\n\n"
        "Шаг 5/6. Ссылка на задание (необязательно), например на GitHub или ИСУ:",
        reply_markup=skip_kb(),
    )


@router.message(StateFilter(CreateDeadline.due), PLAIN_TEXT)
async def create_due_text(
    message: Message, state: FSMContext, deadline_service: DeadlineService
) -> None:
    data = await state.get_data()
    try:
        due = deadline_service.parse_due(data["tz"], message.text or "")
    except DeadlineValidationError as exc:
        await message.answer(f"⚠️ {escape(str(exc))}", reply_markup=due_kb())
        return
    await _ask_url(message, state, data["tz"], to_db(due))


@router.callback_query(CrCb.filter(F.action == "due"), StateFilter(CreateDeadline.due))
async def create_due_quick(
    callback: CallbackQuery, callback_data: CrCb, state: FSMContext,
    deadline_service: DeadlineService,
) -> None:
    data = await state.get_data()
    try:
        due = deadline_service.due_in_days(data["tz"], callback_data.value)
    except DeadlineValidationError as exc:
        await callback.answer(str(exc), show_alert=True)
        return
    await callback.answer()
    if isinstance(callback.message, Message):
        await _ask_url(callback.message, state, data["tz"], to_db(due))


async def _ask_priority(message: Message, state: FSMContext, url: str | None) -> None:
    await state.update_data(url=url)
    await state.set_state(CreateDeadline.priority)
    await message.answer("Шаг 6/6. Приоритет:", reply_markup=create_priority_kb())


@router.message(StateFilter(CreateDeadline.url), PLAIN_TEXT)
async def create_url_text(message: Message, state: FSMContext) -> None:
    try:
        url = validate_url(message.text)
    except DeadlineValidationError as exc:
        await message.answer(f"⚠️ {escape(str(exc))}", reply_markup=skip_kb())
        return
    await _ask_priority(message, state, url)


@router.callback_query(CrCb.filter(F.action == "skip"), StateFilter(CreateDeadline.url))
async def create_url_skip(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    if isinstance(callback.message, Message):
        await _ask_priority(callback.message, state, None)


@router.message(StateFilter(CreateDeadline.priority), PLAIN_TEXT)
async def create_priority_text(message: Message) -> None:
    await message.answer("Выбери приоритет кнопкой под предыдущим сообщением.")


@router.callback_query(CrCb.filter(F.action == "prio"), StateFilter(CreateDeadline.priority))
async def create_finish(
    callback: CallbackQuery, callback_data: CrCb, state: FSMContext,
    user_service: UserService, deadline_service: DeadlineService,
) -> None:
    ctx = await _callback_context(callback, user_service)
    if ctx is None:
        return
    user, message = ctx
    # Сначала забираем данные и очищаем состояние: если кнопку нажали дважды подряд,
    # второе нажатие попадёт в «устаревшее окно», а не создаст дубликат.
    data = await state.get_data()
    await state.clear()
    await callback.answer()
    try:
        deadline = await deadline_service.create(
            user,
            subject=data["subject"],
            title=data["title"],
            description=data.get("description"),
            due_at=from_db(data["due_iso"]),
            url=data.get("url"),
            priority=callback_data.value,
        )
    except (DeadlineValidationError, KeyError) as exc:
        logger.warning("Не удалось создать задание: %r", exc)
        await message.answer(
            "⚠️ Не удалось создать задание (возможно, срок уже прошёл). "
            "Попробуй ещё раз через «➕ Добавить задание»."
        )
        return
    text, markup = _card_screen(deadline_service, user, deadline, VIEW_ACTIVE, 0)
    await message.answer(f"Задание создано ✅\n\n{text}", reply_markup=markup)


@router.callback_query(CrCb.filter())
async def create_stale(callback: CallbackQuery) -> None:
    """Кнопка из старого диалога (он уже завершён или отменён)."""
    await callback.answer(
        "Это окно уже неактуально. Нажми «➕ Добавить задание», чтобы начать заново.",
        show_alert=True,
    )
