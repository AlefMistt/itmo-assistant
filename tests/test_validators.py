import pytest

from utils.validators import is_valid_timezone, normalize_group


@pytest.mark.parametrize("raw, expected", [
    ("m3100", "M3100"),
    ("  R3181 ", "R3181"),
    ("K3320", "K3320"),
])
def test_normalize_group_ok(raw, expected):
    assert normalize_group(raw) == expected


@pytest.mark.parametrize("raw", ["", "  ", "12", "М3100", "M 3100", "'; DROP TABLE users;--"])
def test_normalize_group_rejects(raw):
    assert normalize_group(raw) is None


def test_timezone():
    assert is_valid_timezone("Europe/Moscow")
    assert not is_valid_timezone("Moscow")
    assert not is_valid_timezone("../etc/passwd")
