"""Transfer amounts and fees.

The original function had five problems:

    def calculate_fee(amount):
        fee = amount * 0.3        # 1. 0.3 is 30%, not 3%
        if fee < 2:
            fee == 2              # 2. '==' compares and discards; nothing is assigned
        return round(fee)         # 3. rounds to whole dollars (3.53 -> 4)
                                  # 4. float maths: 117.50 * 0.03 is 3.5249999...,
                                  #    and round() uses banker's rounding
                                  # 5. accepts any amount, including negatives

The fix uses Decimal (exact base-10 arithmetic), rounds half-up to the cent,
applies the USD 2.00 minimum, and refuses amounts outside the allowed range.
"""

import re
from decimal import ROUND_HALF_UP, Decimal

FEE_RATE = Decimal("0.03")
MIN_FEE = Decimal("2.00")
MIN_AMOUNT = Decimal("10.00")
MAX_AMOUNT = Decimal("1000.00")
CENT = Decimal("0.01")

# Plain decimal notation only. Python's Decimal() alone would also accept
# "1_000", "1e3", " 10 " and "Infinity", which a money API should refuse.
_DECIMAL_STRING = re.compile(r"-?[0-9]+(\.[0-9]+)?")


class InvalidAmountError(ValueError):
    """The amount cannot be used for a transfer."""


def parse_amount(value: object) -> Decimal:
    """Turn a JSON value (number or string) into a validated USD amount.

    Floats are converted through str() so that 10.1 becomes Decimal("10.1"),
    not Decimal(10.1) = 10.0999999999999996447286321199499070644378662109375.
    """
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        raise InvalidAmountError("amount must be a number or a numeric string, e.g. 100.00")
    if isinstance(value, str) and not _DECIMAL_STRING.fullmatch(value):
        raise InvalidAmountError("amount must be a number, e.g. 100.00")
    try:
        amount = value if isinstance(value, Decimal) else Decimal(str(value))
    except ArithmeticError:
        raise InvalidAmountError("amount must be a number, e.g. 100.00") from None
    validate_amount(amount)
    return amount.quantize(CENT)


def validate_amount(amount: Decimal) -> None:
    if not amount.is_finite():
        raise InvalidAmountError("amount must be a finite number")
    # Range first: quantize() raises on huge values such as 1E+30.
    if not MIN_AMOUNT <= amount <= MAX_AMOUNT:
        raise InvalidAmountError(f"amount must be between {MIN_AMOUNT} and {MAX_AMOUNT} USD")
    if amount != amount.quantize(CENT, rounding=ROUND_HALF_UP):
        raise InvalidAmountError("amount must have at most 2 decimal places (whole cents)")


def calculate_fee(amount: Decimal) -> Decimal:
    """3% of the amount, rounded half-up to the cent, with a USD 2.00 minimum."""
    if not isinstance(amount, Decimal):
        # Refuse floats outright: by the time a float arrives, precision may already be lost.
        raise TypeError("amount must be a Decimal")
    validate_amount(amount)
    fee = (amount * FEE_RATE).quantize(CENT, rounding=ROUND_HALF_UP)
    return max(fee, MIN_FEE)


def calculate_total(amount: Decimal) -> tuple[Decimal, Decimal]:
    """Return (fee, total). The customer pays the amount plus the fee."""
    fee = calculate_fee(amount)
    return fee, (amount + fee).quantize(CENT)
