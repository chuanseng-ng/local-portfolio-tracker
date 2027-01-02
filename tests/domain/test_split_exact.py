"""Split adjustment against exact rational arithmetic. Random, invented figures
from a fixed seed."""

import random
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

from domain.ledger import Txn
from domain.pricing import adjust_price_for_splits
from setup.money import fmt_money, fmt_price

CASES = 5000
PRICED = date(2024, 1, 1)
TERMS = [
    (2, 1),
    (3, 1),
    (10, 1),
    (3, 2),
    (1, 3),
    (1, 10),
    (1, 4),
    (2, 3),
    (7, 5),
    (1, 7),
    (3, 7),
]


def split(day: int, new: int, old: int) -> Txn:
    return Txn(
        None,
        PRICED + timedelta(days=day),
        "Split",
        Decimal(0),
        Decimal(0),
        Decimal(0),
        Decimal(new) / Decimal(old),
        Decimal(new),
        Decimal(old),
    )


def half_up(exact: Fraction, places: int) -> Decimal:
    """``exact``, which is not negative, rounded as the app rounds."""
    scaled = exact * 10**places
    whole, rest = divmod(scaled.numerator, scaled.denominator)
    if 2 * rest >= scaled.denominator:
        whole += 1
    return Decimal(whole).scaleb(-places)


def shown(text: str) -> Decimal:
    return Decimal(text.removeprefix("S$ ").replace(",", ""))


def check(price: Decimal, units: Decimal, terms: list[tuple[int, int]]) -> None:
    ratio = Fraction(1)
    for new, old in terms:
        ratio *= Fraction(new, old)
    history = [split(day, new, old) for day, (new, old) in enumerate(terms, 1)]
    adjusted, changed = adjust_price_for_splits(price, PRICED, history)
    exact = Fraction(price) / ratio
    case = f"{price} x {units} after {terms}"
    assert changed == (ratio != 1), case
    assert shown(fmt_price(adjusted)) == half_up(exact, 4), case
    # The product is what a market value or the yearly dividends are shown from.
    assert shown(fmt_money(units * adjusted, "S$")) == half_up(
        exact * Fraction(units), 2
    ), case


def test_random_prices_and_chains_match_exact_arithmetic() -> None:
    random_ = random.Random(20270102)  # noqa: S311 - repeatable, not secret
    for _ in range(CASES):
        terms = [random_.choice(TERMS) for _ in range(random_.randint(1, 4))]
        if random_.random() < 0.15:  # a chain that cancels out
            terms += [(old, new) for new, old in terms]
        price = Decimal(random_.randint(1, 10**9)).scaleb(-random_.randint(0, 6))
        units = Decimal(random_.randint(1, 10**6)).scaleb(-random_.randint(0, 3))
        check(price, units, terms)


def test_values_that_fall_exactly_on_half_a_cent_round_up() -> None:
    random_ = random.Random(7171)  # noqa: S311 - repeatable, not secret
    done = 0
    while done < CASES:
        terms = [random_.choice(TERMS) for _ in range(random_.randint(1, 3))]
        ratio = Fraction(1)
        for new, old in terms:
            ratio *= Fraction(new, old)
        units = random_.choice([1, 3, 7, 9, 21, 30, 300, 700])
        value = Fraction(2 * random_.randint(1, 10**6) + 1, 200)  # x.xx5
        price = value * ratio / units
        millionths = price * 10**6
        if millionths.denominator != 1:
            continue  # not a price that could be typed
        done += 1
        check(Decimal(millionths.numerator).scaleb(-6), Decimal(units), terms)


def test_half_a_cent_after_a_split_that_does_not_come_out() -> None:
    history = [split(1, 3, 1)]
    adjusted, _ = adjust_price_for_splits(Decimal("17353.035"), PRICED, history)
    total = (Decimal(1) * adjusted).quantize(Decimal("0.01"), ROUND_HALF_UP)
    assert total == Decimal("5784.35")


def test_splits_that_cancel_out_are_not_called_an_adjustment() -> None:
    history = [split(1, 1, 3), split(2, 3, 1)]
    price = Decimal("12.345")
    assert adjust_price_for_splits(price, PRICED, history) == (price, False)
