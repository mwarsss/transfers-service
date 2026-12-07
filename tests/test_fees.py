"""Unit tests for the fee calculation. No database needed."""

from decimal import Decimal

import pytest

from app.fees import InvalidAmountError, calculate_fee, calculate_total, parse_amount


# The five cases from the brief.
@pytest.mark.parametrize(
    ("amount", "expected_fee"),
    [
        ("10.00", "2.00"),
        ("50.00", "2.00"),
        ("66.67", "2.00"),  # 3% is 2.0001, which rounds to 2.00
        ("100.00", "3.00"),
        ("1000.00", "30.00"),
    ],
)
def test_brief_cases(amount, expected_fee):
    assert calculate_fee(Decimal(amount)) == Decimal(expected_fee)


@pytest.mark.parametrize(
    ("amount", "expected_fee"),
    [
        ("66.66", "2.00"),  # 1.9998 -> 2.00, the minimum
        ("66.83", "2.00"),  # 2.0049 -> 2.00, last amount at the minimum
        ("66.84", "2.01"),  # 2.0052 -> 2.01, first amount above the minimum
        ("117.50", "3.53"),  # exactly 3.525: half-up gives 3.53
        ("250.50", "7.52"),  # 7.515 -> 7.52
        ("999.99", "30.00"),  # 29.9997 -> 30.00
    ],
)
def test_rounding_and_minimum_edges(amount, expected_fee):
    assert calculate_fee(Decimal(amount)) == Decimal(expected_fee)


def test_117_50_shows_why_float_was_wrong():
    # Float maths gets this case wrong: 117.50 * 0.03 is stored as 3.52499999...
    assert round(117.50 * 0.03, 2) == 3.52
    assert calculate_fee(Decimal("117.50")) == Decimal("3.53")


def test_fee_always_has_two_decimal_places():
    assert str(calculate_fee(Decimal("100"))) == "3.00"
    assert str(calculate_fee(Decimal("10"))) == "2.00"


def test_every_valid_amount_matches_an_integer_cents_oracle():
    """Check all 99,001 valid amounts against an independent integer-only formula.

    fee_cents = max(200, round_half_up(amount_cents * 3 / 100)), computed with
    integer division so it shares no code or decimal logic with calculate_fee.
    """
    for cents in range(1_000, 100_001):
        oracle_fee_cents = max(200, (cents * 3 + 50) // 100)
        fee, total = calculate_total(Decimal(cents) / 100)
        assert fee == Decimal(oracle_fee_cents) / 100, cents
        assert total == Decimal(cents + oracle_fee_cents) / 100, cents


def test_total_is_amount_plus_fee():
    assert calculate_total(Decimal("117.50")) == (Decimal("3.53"), Decimal("121.03"))
    assert calculate_total(Decimal("10.00")) == (Decimal("2.00"), Decimal("12.00"))


@pytest.mark.parametrize("amount", ["9.99", "1000.01", "0", "-50.00", "1E+30"])
def test_out_of_range_amounts_are_rejected(amount):
    with pytest.raises(InvalidAmountError, match=r"between 10\.00 and 1000\.00"):
        calculate_fee(Decimal(amount))


def test_sub_cent_amounts_are_rejected():
    with pytest.raises(InvalidAmountError, match="2 decimal places"):
        calculate_fee(Decimal("100.005"))


@pytest.mark.parametrize("amount", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_amounts_are_rejected(amount):
    with pytest.raises(InvalidAmountError, match="finite"):
        calculate_fee(Decimal(amount))


def test_float_input_is_refused():
    with pytest.raises(TypeError):
        calculate_fee(100.0)


# parse_amount turns a JSON value into a Decimal amount.
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (100, "100.00"),
        (10.1, "10.10"),  # via str(): no binary float noise
        ("250.5", "250.50"),
        ("99.99", "99.99"),
        (1e3, "1000.00"),  # a JSON number in exponent form is still a number
        (Decimal("10"), "10.00"),
    ],
)
def test_parse_amount_accepts_numbers_and_numeric_strings(raw, expected):
    parsed = parse_amount(raw)
    assert parsed == Decimal(expected)
    assert str(parsed) == expected


@pytest.mark.parametrize(
    "raw",
    [
        *(True, False, None, [], {}),
        *("abc", "", "10,00", "nan", "Infinity", "0x10"),
        # Python's Decimal() accepts all of these; a money API should not:
        *("1_000.00", "1e3", " 99.99 ", "+50", ".5", "50.", "\u0661\u0660\u0660"),
    ],
)
def test_parse_amount_rejects_non_numbers(raw):
    with pytest.raises(InvalidAmountError):
        parse_amount(raw)
