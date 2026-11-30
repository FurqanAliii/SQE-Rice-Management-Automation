from types import SimpleNamespace

import pytest

from accounts.services import PROFILE_REQUIRED_FIELDS, profile_status


def complete_company(**overrides):
    fields = {field: "filled" for field, _label in PROFILE_REQUIRED_FIELDS}
    fields.update(overrides)
    return SimpleNamespace(**fields)


def test_profile_status_is_complete_when_all_required_fields_are_filled():
    result = profile_status(complete_company())

    assert result == {"complete": True, "percent": 100, "missing": []}


@pytest.mark.parametrize(
    ("company", "expected_percent"),
    [
        (None, 0),
        (complete_company(address="   "), 90),
        (complete_company(bank_ifsc=""), 90),
    ],
)
def test_profile_status_lists_missing_required_fields(company, expected_percent):
    result = profile_status(company)

    assert result["complete"] is False
    assert result["percent"] == expected_percent
    assert result["missing"]
