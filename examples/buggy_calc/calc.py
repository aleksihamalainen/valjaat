"""Small helpers for summarising a list of prices."""


def total(prices: list[float]) -> float:
    return sum(prices)


def average(prices: list[float]) -> float:
    if not prices:
        raise ValueError("average of an empty list")
    return total(prices) / len(prices)


def percent_change(old: float, new: float) -> float:
    """How much `new` differs from `old`, as a percentage of `old`."""
    if old == 0:
        raise ValueError("percent change from zero")
    return (new - old) / new * 100


def apply_discount(price: float, percent: float) -> float:
    return round(price * (1 - percent / 100), 2)
