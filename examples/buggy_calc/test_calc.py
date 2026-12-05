import pytest
from calc import apply_discount, average, percent_change, total


def test_total() -> None:
    assert total([1.5, 2.5, 6.0]) == 10.0


def test_average() -> None:
    assert average([2.0, 4.0, 9.0]) == 5.0


def test_average_of_nothing_fails() -> None:
    with pytest.raises(ValueError):
        average([])


def test_percent_change_up() -> None:
    assert percent_change(50.0, 75.0) == 50.0


def test_percent_change_down() -> None:
    assert percent_change(80.0, 60.0) == -25.0


def test_apply_discount() -> None:
    assert apply_discount(19.99, 10) == 17.99
