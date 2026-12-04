"""Reference spending for a household of this size (docs/phases/phase-10.md §7.15 (e), D324).
Data: household_reference.yaml beside this module (Destatis, EVS 2023; research in
docs/design/budget-reference-figures.md). Pure: no I/O beyond reading that file.

- **The household's type** (`household_type`): a couple (two owners) by its children under
  18: couple_0, couple_1, couple_2, couple_3plus. Any other household (one owner, three or
  more) has no row in the table and gets no reference, so nothing is cut or capped by one.
- **Uprating on read** (§5.1 of the research): the stored 2023 euros × the newest consumer
  price index ÷ the 2023 average (126,5 ÷ 116,7), to the cent half-up; one overall factor,
  never per category.
- **Weak** references (housing, health, travel) compare only: `usable` is False, so they never
  cut a need nor cap a category (D324 amended 1 Dec 2026).
- `cap_percent_without_goal` (Q-O196): without a goal a category is proposed at no more than
  this share of its usable reference.

Outside rules/health/ and rules/plan/, so services.health.rule_version() does not change with it.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from functools import cache
from importlib.resources import files

import yaml

from hausbuch.schemas.allocation import AllocationCategory as C

CENT = Decimal("0.01")
WEAK = "weak"
TYPES = ("couple_0", "couple_1", "couple_2", "couple_3plus")


@dataclass(frozen=True)
class Reference:
    """One reference row: its key, the app codes whose Σ it is compared with, its strength and
    the euros per household type in the table's year's prices."""

    key: str
    codes: frozenset[C]
    strength: str
    monthly_eur: Mapping[str, Decimal]
    derived: bool
    measures: str

    @property
    def usable(self) -> bool:
        """Whether it may cut or cap (D324 amended: a weak one compares only)."""
        return self.strength != WEAK


@dataclass(frozen=True)
class ReferenceTable:
    version: int
    year: int
    index_base: Decimal  # the price index's average of the table's year
    index_latest: Decimal
    index_month: str
    cap_percent: Decimal
    rows: tuple[Reference, ...]
    no_reference: frozenset[C]

    def uprated(self, amount: Decimal) -> Decimal:
        """2023 euros in today's prices: × latest ÷ base, to the cent half-up."""
        return (amount * self.index_latest / self.index_base).quantize(CENT, ROUND_HALF_UP)

    def for_type(self, household: str | None) -> dict[str, "TypedReference"]:
        """Each row for the household's type, uprated; {} without a type."""
        if household is None:
            return {}
        return {
            r.key: TypedReference(
                key=r.key,
                codes=r.codes,
                usable=r.usable,
                strength=r.strength,
                monthly=self.uprated(r.monthly_eur[household]),
            )
            for r in self.rows
        }


@dataclass(frozen=True)
class TypedReference:
    """A reference for one household type in today's prices (what rules/budget/fixed_budget.py
    reads)."""

    key: str
    codes: frozenset[C]
    usable: bool
    monthly: Decimal
    strength: str = "approximate"


@cache
def table() -> ReferenceTable:
    """household_reference.yaml, checked: each key once, each app code in at most one row and
    never also listed without a reference, every type valued in every row."""
    text = (files("hausbuch.rules.budget") / "household_reference.yaml").read_text("utf-8")
    data = yaml.safe_load(text)
    rows = []
    seen: set[C] = set()
    for row in data["references"]:
        codes = frozenset(C(c) for c in row["app_codes"])
        if codes & seen:
            raise ValueError(f"household_reference.yaml: {row['key']} repeats a code")
        seen |= codes
        euros = {t: Decimal(str(row["monthly_eur"][t])) for t in TYPES}
        rows.append(
            Reference(
                key=row["key"],
                codes=codes,
                strength=row["strength"],
                monthly_eur=euros,
                derived=bool(row["derived"]),
                measures=row["measures"],
            )
        )
    keys = [r.key for r in rows]
    if len(keys) != len(set(keys)):
        raise ValueError("household_reference.yaml: a key twice")
    none = frozenset(C(c) for c in data["no_reference"])
    if none & seen:
        raise ValueError("household_reference.yaml: a code both with and without a reference")
    index = data["price_index"]
    return ReferenceTable(
        version=data["version"],
        year=int(data["source"]["year"]),
        index_base=Decimal(index["base_year_average"]["value"]),
        index_latest=Decimal(index["latest"]["value"]),
        index_month=str(index["latest"]["month"]),
        cap_percent=Decimal(data["cap_percent_without_goal"]),
        rows=tuple(rows),
        no_reference=none,
    )


def household_type(owners: int, children_under_18: int) -> str | None:
    """The table's row for the household: a couple by its children under 18; None for any
    other household (the table has no row for it, so no reference)."""
    if owners != 2 or children_under_18 < 0:
        return None
    return TYPES[min(children_under_18, 3)]


__all__ = ["Reference", "ReferenceTable", "TypedReference", "household_type", "table"]
