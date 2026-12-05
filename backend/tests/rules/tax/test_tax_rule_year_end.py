"""D329, the December checklist (docs/phases/phase-3.md; fixture year_end.yaml)."""

from datetime import date

import pytest
from fixture_models_phase3 import YearEndFixture, load

from hausbuch.rules.lots import tax_free_from
from hausbuch.rules.tax import year_end

YEAR_END = load("year_end")
assert isinstance(YEAR_END, YearEndFixture)


@pytest.mark.rule
@pytest.mark.parametrize("case", YEAR_END.cases, ids=lambda c: c.id)
def test_year_end(case):
    assert year_end.checklist(case.today, case.bills, case.lots, case.payments) == case.expect


@pytest.mark.rule
def test_fixture_lots_carry_the_lot_rules_day():
    """Every lot of the fixture has the tax-free day rules.lots gives its purchase day, so the
    fixture never tests a day the Krypto tab could not show."""
    for case in YEAR_END.cases:
        for lot in case.lots:
            assert tax_free_from(lot.acquired_on) == lot.tax_free_from, (case.id, lot.lot_id)


@pytest.mark.rule
def test_every_december_day_is_shown_and_no_other():
    assert year_end.shown(date(2026, 12, 1)) and year_end.shown(date(2026, 12, 31))
    assert not year_end.shown(date(2026, 11, 30)) and not year_end.shown(date(2027, 1, 1))
