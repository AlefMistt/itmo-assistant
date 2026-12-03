from aiogram.fsm.state import State, StatesGroup


class CreateDeadline(StatesGroup):
    subject = State()
    title = State()
    description = State()
    due = State()
    url = State()
    priority = State()


class EditDeadline(StatesGroup):
    value = State()   # какое задание и поле правим — лежит в данных FSM
