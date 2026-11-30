import pytest

from accounts.validators import (
    gstin_check_digit,
    gstin_problem,
    mobile_problem,
    mobile_variants,
    normalize_mobile,
    normalize_username,
    state_from_gstin,
    username_problem,
)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("  Sharma.Rice ", "sharma.rice"),
        ("RAJESH_7", "rajesh_7"),
        ("", ""),
    ],
)
def test_normalize_username(raw, expected):
    assert normalize_username(raw) == expected


@pytest.mark.parametrize(
    ("username", "valid"),
    [
        ("rice.traders7", True),
        ("abcd", True),
        ("abc", False),
        ("rice..traders", False),
        ("_rice", False),
        ("admin", False),
        ("a" * 21, False),
    ],
)
def test_username_problem(username, valid):
    assert (username_problem(username) is None) is valid


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+91 98765-43210", "9876543210"),
        ("098765 43210", "9876543210"),
        ("9876543210", "9876543210"),
        ("", ""),
    ],
)
def test_normalize_mobile(raw, expected):
    assert normalize_mobile(raw) == expected


@pytest.mark.parametrize(
    ("digits", "has_problem"),
    [
        ("9876543210", False),
        ("6000000000", False),
        ("5876543210", True),
        ("987654321", True),
        ("", True),
    ],
)
def test_mobile_problem(digits, has_problem):
    assert (mobile_problem(digits) is not None) is has_problem


def test_mobile_variants_include_legacy_stored_formats():
    assert mobile_variants("9876543210") == [
        "9876543210",
        "09876543210",
        "919876543210",
        "+919876543210",
        "+91 9876543210",
    ]


def test_gstin_accepts_valid_checksum_and_maps_state():
    first_fourteen = "10AABCS1234K1Z"
    gstin = first_fourteen + gstin_check_digit(first_fourteen)

    assert gstin_problem(gstin) is None
    assert state_from_gstin(gstin) == "Bihar"


@pytest.mark.parametrize(
    "gstin",
    [
        "10AABCS1234K1Z0",
        "99AABCS1234K1Z5",
        "not-a-gstin",
    ],
)
def test_gstin_rejects_bad_checksum_state_or_format(gstin):
    assert gstin_problem(gstin) is not None
