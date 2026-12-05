"""Whether a household spending payment is one-off (docs/phases/phase-10.md §7.18 (f) 1, D334).
Fixture: tests/fixtures/phase10/spending_kind.yaml `one_off_cases`.

Pure: no I/O. Inside rules/health/, so services.health.rule_version() moves with this file:
the thresholds and the everyday codes are constants here, never rule data outside the hash.

Decided per payment by code, first match wins (`step` names it):

1. `mark`: a person's answer on the payment, `one_off` → one-off, `regular` → regular
   (`auto`, or none, is no answer: the app decides);
2. `everyday`: an everyday code (EVERYDAY_CODES) → regular;
3. `series`: the payment is part of a series, D296's (every series the detection finds,
   whatever its state or answer) or the AI's (rules.recurring.series.ai_series) → regular;
4. `payee`: a person's `payee_regular` on its payee, no later `payee_auto` → regular;
5. `ai`: the AI's kind at its threshold (JUDGEMENT_THRESHOLD): `one_off_purchase` → one-off,
   `subscription` or `running` → regular (the AI wins over the size, both ways);
6. `size`: the amount at least SIZE_MIN and at least SIZE_FACTOR × the code's median month
   (`median_month`, over the months of the household's history only, at least
   SIZE_MIN_MONTHS of them, else the step is skipped) → one-off;
7. `none`: else regular.

A payment's code alone never makes it one-off: D307's one-off codes no longer count (the
switch „Was als einmalig zählt“ went); the household month gets the decided payments as its
`one_off_ids` and no one-off codes (services.health).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from statistics import median

from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.recurring import OneOffStep, SpendingJudgementKind, SpendingMarkAnswer

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
SIZE_MIN = Decimal("250.00")
SIZE_FACTOR = 3
MEDIAN_MONTHS = 12  # the calendar months before the payment's month
# Amended 5 Dec 2026 (§7.18 (f) 1 step 6): the median reads only months of the household's
# history, and needs this many of them (as D231's three months for a mean), else no size step.
SIZE_MIN_MONTHS = 3
# The codes whose payments are never one-off and never sent to the model (§7.18 (e) 1): the
# frontend's EVERYDAY_CODES until 5 Dec 2026, moved here.
EVERYDAY_CODES: frozenset[C] = frozenset(
    {
        C.HH_SUPERMARKET,
        C.HH_DRUGSTORE,
        C.HH_BAKERY,
        C.HH_GROCERIES,
        C.HH_FUEL,
        C.HH_PUBLIC_TRANSPORT,
    }
)
# Q-O204 (the orchestrator's default, 5 Dec 2026): a judgement counts only at `high`.
JUDGEMENT_THRESHOLD: Mapping[SpendingJudgementKind, Decimal] = {
    SpendingJudgementKind.ONE_OFF_PURCHASE: Decimal("0.90"),
    SpendingJudgementKind.SUBSCRIPTION: Decimal("0.90"),
    SpendingJudgementKind.RUNNING: Decimal("0.90"),
}


@dataclass(frozen=True)
class KindJudged:
    """The AI's newest kind of one payment, as stored (spending_judgement)."""

    kind: SpendingJudgementKind
    confidence: Decimal


@dataclass(frozen=True)
class OneOffDecision:
    one_off: bool
    step: OneOffStep


def counts(judgement: KindJudged | None) -> bool:
    """Whether a judgement is at its kind's threshold."""
    return judgement is not None and judgement.confidence >= JUDGEMENT_THRESHOLD[judgement.kind]


def is_one_off(
    *,
    amount: Decimal,
    code: C,
    mark: SpendingMarkAnswer | None,
    in_series: bool,
    payee_regular: bool,
    judgement: KindJudged | None,
    median_month: Decimal | None,
) -> OneOffDecision:
    """The decision for one payment (see the module). `amount`: what was paid, positive;
    `mark`: the newest answer on the payment; `payee_regular`: the newest answer on its payee
    is `payee_regular`; `median_month` None: too little history, the size step is skipped."""
    if mark is SpendingMarkAnswer.ONE_OFF:
        return OneOffDecision(True, OneOffStep.MARK)
    if mark is SpendingMarkAnswer.REGULAR:
        return OneOffDecision(False, OneOffStep.MARK)
    if code in EVERYDAY_CODES:
        return OneOffDecision(False, OneOffStep.EVERYDAY)
    if in_series:
        return OneOffDecision(False, OneOffStep.SERIES)
    if payee_regular:
        return OneOffDecision(False, OneOffStep.PAYEE)
    if judgement is not None and counts(judgement):
        one_off = judgement.kind is SpendingJudgementKind.ONE_OFF_PURCHASE
        return OneOffDecision(one_off, OneOffStep.AI)
    if median_month is not None and amount >= SIZE_MIN and amount >= SIZE_FACTOR * median_month:
        return OneOffDecision(True, OneOffStep.SIZE)
    return OneOffDecision(False, OneOffStep.NONE)


def _month(day: date) -> tuple[int, int]:
    return day.year, day.month


def months_before(day: date, count: int = MEDIAN_MONTHS) -> list[tuple[int, int]]:
    """The `count` calendar months before `day`'s month, oldest first."""
    year, month = _month(day)
    out = []
    for _ in range(count):
        month -= 1
        if month == 0:
            year, month = year - 1, 12
        out.append((year, month))
    return list(reversed(out))


def code_months(
    lines: Iterable[tuple[date, C, Decimal]],
) -> dict[C, dict[tuple[int, int], Decimal]]:
    """Per code its spending per calendar month: (booking date, code, signed amount as booked)
    of the spending lines in, money out positive, a refund of the code lowering its month
    (D297's figures)."""
    out: dict[C, dict[tuple[int, int], Decimal]] = {}
    for day, code, amount in lines:
        per = out.setdefault(code, {})
        per[_month(day)] = per.get(_month(day), ZERO) - amount
    return out


def median_month(
    per_month: Mapping[tuple[int, int], Decimal],
    day: date,
    first_month: tuple[int, int] | None,
) -> Decimal | None:
    """The code's median month over those of the MEDIAN_MONTHS calendar months before `day`'s
    month that are on or after `first_month` (the household's first month with private data),
    a month without a payment counting 0 (D297's figure); None with fewer than SIZE_MIN_MONTHS
    such months or no first month (amended 5 Dec 2026)."""
    if first_month is None:
        return None
    window: Sequence[tuple[int, int]] = [m for m in months_before(day) if m >= first_month]
    if len(window) < SIZE_MIN_MONTHS:
        return None
    return Decimal(median([per_month.get(m, ZERO) for m in window])).quantize(CENT)
