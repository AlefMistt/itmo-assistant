from aiogram.fsm.state import State, StatesGroup


class ProfileStates(StatesGroup):
    waiting_group = State()
    waiting_timezone = State()
