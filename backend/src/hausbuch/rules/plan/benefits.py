"""The family benefits the app proposes for a planned parental leave (docs/phases/phase-10.md
§7.25 (e), D366): Basiselterngeld per §2 BEEG and Kindergeld per §66 EStG, from the versioned
rule data in benefits.yaml. Fixture: tests/fixtures/phase10/family_benefits.yaml.

A proposal only („Vorschlag der App“): the household confirms or edits it (principle 7). The
income Elterngeld is computed from is the person's monthly net pay as the app knows it, an
approximation of §§2c–2f BEEG's own net (gross less flat-rate taxes and 21 % social
contributions). Pure: no I/O but the packaged YAML.
"""

from dataclasses import dataclass
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal
from functools import cache
from importlib.resources import files

import yaml

ZERO = Decimal("0.00")


@dataclass(frozen=True)
class ElterngeldRule:
    rate: Decimal
    low_below: Decimal
    high_above: Decimal
    step_euros: Decimal
    step_rate: Decimal
    rate_max: Decimal
    rate_min: Decimal
    income_cap: Decimal
    minimum: Decimal
    maximum: Decimal
    months_per_parent: int


@dataclass(frozen=True)
class BenefitSource:
    name: str
    url: str
    read_on: str


@dataclass(frozen=True)
class BenefitRules:
    elterngeld: dict[int, ElterngeldRule]
    kindergeld: dict[int, Decimal]
    kindergeld_months: int
    sources: tuple[BenefitSource, ...]


@cache
def benefit_rules() -> BenefitRules:
    data = yaml.safe_load((files("hausbuch.rules.plan") / "benefits.yaml").read_text("utf-8"))
    eg = {
        int(year): ElterngeldRule(
            **{k: (int(v) if k == "months_per_parent" else Decimal(str(v))) for k, v in row.items()}
        )
        for year, row in data["elterngeld"].items()
    }
    kg = data["kindergeld"]
    return BenefitRules(
        elterngeld=eg,
        kindergeld={int(y): Decimal(str(v)) for y, v in kg["monthly"].items()},
        kindergeld_months=int(kg["months"]),
        sources=tuple(
            BenefitSource(name=s["name"], url=s["url"], read_on=str(s["read_on"]))
            for s in data["sources"]
        ),
    )


def _of_year[T](by_year: dict[int, T], year: int) -> T | None:
    """The year's row, else the newest earlier one; None before the first."""
    known = [y for y in by_year if y <= year]
    return by_year[max(known)] if known else None


def elterngeld_rate(income: Decimal, year: int) -> Decimal | None:
    """§2 Abs. 1, 2 BEEG: the replacement rate for a monthly income before the birth, in whole
    2-euro steps („für je 2 Euro“) of 0.1 percentage points below 1 000 € or above 1 200 €,
    between 65 % and 100 %."""
    rule = _of_year(benefit_rules().elterngeld, year)
    if rule is None:
        return None
    if income < rule.low_below:
        steps = ((rule.low_below - income) / rule.step_euros).to_integral_value(ROUND_FLOOR)
        return min(rule.rate_max, rule.rate + steps * rule.step_rate)
    if income > rule.high_above:
        capped = min(income, rule.income_cap)
        steps = ((capped - rule.high_above) / rule.step_euros).to_integral_value(ROUND_FLOOR)
        return max(rule.rate_min, rule.rate - steps * rule.step_rate)
    return rule.rate


def elterngeld(income: Decimal | None, year: int) -> Decimal | None:
    """Basiselterngeld a month for a person whose monthly net pay before the birth is `income`
    (None or 0: no income, the minimum, §2 Abs. 4): the income, at most the cap of §2 Abs. 3
    Satz 2, times the rate, to the cent half-up, between the minimum and the maximum. None
    before the rule's first year."""
    rule = _of_year(benefit_rules().elterngeld, year)
    if rule is None:
        return None
    base = max(ZERO, income or ZERO)
    rate = elterngeld_rate(base, year)
    assert rate is not None
    amount = (min(base, rule.income_cap) * rate).quantize(Decimal("0.01"), ROUND_HALF_UP)
    return min(rule.maximum, max(rule.minimum, amount))


def elterngeld_months(year: int) -> int | None:
    """§4 Abs. 4 BEEG: the most monthly amounts of Basiselterngeld one parent draws."""
    rule = _of_year(benefit_rules().elterngeld, year)
    return None if rule is None else rule.months_per_parent


def kindergeld(year: int) -> Decimal | None:
    """§66 Abs. 1 EStG: the monthly Kindergeld per child in `year` (a later year than the rule
    data knows uses the newest; None before the first)."""
    return _of_year(benefit_rules().kindergeld, year)


def kindergeld_months() -> int:
    """§66 Abs. 2, §32 Abs. 3 EStG: the months Kindergeld is paid from the birth month on."""
    return benefit_rules().kindergeld_months
