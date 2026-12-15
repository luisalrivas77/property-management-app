"""rules/tax/elster/offices.py: states, names and the test case of a test send (data from
ERiC 45.2.6.0's Finanzamtsdaten.ods and the developer handbook §6.5.1)."""

import pytest

from hausbuch.rules.tax.elster import offices


def test_every_named_office_has_a_state_and_every_test_office_is_in_its_state():
    assert len(offices.OFFICE_NAMES) == 747
    assert all(offices.state_of(number) for number in offices.OFFICE_NAMES)
    for state, office in offices.TEST_OFFICE_BY_STATE.items():
        assert offices.state_of(office) == state
        assert office in offices.OFFICE_NAMES
    assert set(offices.TEST_OFFICE_BY_STATE) == set(offices.STATE_BY_PREFIX.values())


def test_the_names():
    assert offices.office_name("9198") == "Testfinanzamt OF-Bereich München"
    assert offices.office_name("0000") is None and offices.office_name(None) is None


@pytest.mark.parametrize(
    ("state", "religions", "expected"),
    [
        ("BY", ("03", "03"), ("9198", "9198011310029")),
        ("BY", ("02", "02"), ("9198", "9198011310037")),
        ("BY", ("11", "11"), ("9198", "9198011310045")),
        ("BY", ("11", "02"), ("9198", "9198011310193")),
        ("BY", ("03", "02"), ("9198", "9198011310207")),
        ("BY", ("03",), ("9198", "9198011310010")),
        ("BY", ("02", "11"), None),  # not in table 6-5
        ("BY", (None, None), None),
        ("NW", ("03", "03"), None),  # test tax numbers exist for Bavaria only
        (None, ("03", "03"), None),
    ],
)
def test_the_test_case(state, religions, expected):
    assert offices.elster_test_case(state, religions) == expected


def test_the_test_tax_numbers_are_the_handbooks_in_elster_form():
    """198/113/UUUUP → 9 198 0 113 UUUUP (Bavaria's 13-digit form, as spike.TEST_TAX_NUMBER)."""
    numbers = [
        *offices.TEST_TAX_NUMBERS_MARRIED.values(),
        *offices.TEST_TAX_NUMBERS_SINGLE.values(),
    ]
    assert all(n.startswith("91980113") and len(n) == 13 for n in numbers)
