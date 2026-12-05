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
5. `category` (amended 5 Dec 2026, §7.18 (n) 2): a code whose spending recurs by nature
   (RECURRING_CODES: eating out, clothing, getting around, car upkeep, travel, subscriptions
   and contracts) → regular, so neither the AI nor the size makes it one-off (a person's mark,
   step 1, still does);
6. `ai`: the AI's kind at its threshold (JUDGEMENT_THRESHOLD): `one_off_purchase` → one-off
   on a payment of at least AI_ONE_OFF_MIN only (amended 5 Dec 2026, §7.18 (n) 3; below it
   the judgement decides nothing), `subscription` or `running` → regular at any amount (the
   AI wins over the size, both ways);
7. `size`: the amount at least SIZE_MIN and at least SIZE_FACTOR × the code's median month
   (`median_month`, over the months of the household's history only, at least
   SIZE_MIN_MONTHS of them, else the step is skipped) → one-off;
8. `none`: else regular.

A one-off is a payment the household is not expected to make every year (Luis, 5 Dec 2026): a
kitchen, a car, a laptop, a wedding. `question` says which payments Zu prüfen asks about
(§7.18 (n) 4).

A payment's code alone never makes it one-off: D307's one-off codes no longer count (the
switch „Was als einmalig zählt“ went); the household month gets the decided payments as its
`one_off_ids` and no one-off codes (services.health).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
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
# §7.18 (n) 2 (amended 5 Dec 2026, Luis: „One-offs should be payments that you're not expected
# to make every year“): the codes whose spending recurs by nature, never one-off by the AI or by
# the size; unlike EVERYDAY_CODES a person may still mark them, and they are still judged (a
# subscription there makes the AI's series). Left out on purpose: hh_car_purchase, hh_outings
# (event tickets, Q-O209 (b)), hh_sport, hh_leisure_travel (the catch-all „Sonstige Freizeit &
# Hobbys“, Q-O210), and the parent codes hh_housing and hh_mobility.
RECURRING_CODES: frozenset[C] = frozenset(
    {
        # eating out
        C.HH_DINING,
        C.HH_RESTAURANT,
        C.HH_CAFE,
        C.HH_BAR,
        C.HH_SWEETS,
        C.HH_FAST_FOOD,
        C.HH_DELIVERY,
        # groceries and drugstore (beside the everyday codes)
        C.HH_PHARMACY,
        C.HH_PERSONAL_CARE,
        # clothing
        C.HH_CLOTHING,
        # getting around (fuel and public transport are everyday codes)
        C.HH_TAXI,
        C.HH_PARKING,
        C.HH_CAR_TAX,
        # car upkeep (Q-O209 (a), Luis 5 Dec 2026: „Yearly, count as normal“)
        C.HH_CAR_SERVICE,
        # travel (Luis's follow-up of 5 Dec 2026: holidays and business trips recur every year)
        C.HH_TRAVEL,
        C.HH_FLIGHTS,
        C.HH_LODGING,
        # subscriptions and contracts: Abos & Verträge, telecom, insurance, the home's contracts
        C.HH_SUBSCRIPTIONS,
        C.HH_STREAMING,
        C.HH_PAY_TV,
        C.HH_MUSIC_AUDIO,
        C.HH_SOFTWARE,
        C.HH_CLOUD,
        C.HH_GAMING,
        C.HH_NEWS,
        C.HH_MEMBERSHIPS,
        C.HH_TELECOM,
        C.HH_MOBILE_PHONE,
        C.HH_INTERNET,
        C.HH_INSURANCE,
        C.HH_INS_CAR,
        C.HH_INS_LIABILITY_CONTENTS,
        C.HH_INS_HEALTH,
        C.HH_INS_LIFE,
        C.HH_RENT,
        C.HH_ENERGY,
        C.HH_BROADCAST_FEE,
        C.HH_FLAT_SEARCH,
        C.HH_CHILDCARE,
    }
)
# §7.18 (n) 3 (amended 5 Dec 2026): the AI's one-off counts, and „Einmalig?“ is asked, only on a
# payment of at least this much; a smaller purchase is carried by the month's variable spending.
AI_ONE_OFF_MIN = Decimal("150.00")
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


class Question(StrEnum):
    """Zu prüfen's question on a payment (§7.18 (e) 5, (n) 4)."""

    ONE_OFF = "one_off"  # „Einmalig?“
    SUBSCRIPTION = "subscription"  # „Ein Abo?“


def counts(judgement: KindJudged | None) -> bool:
    """Whether a judgement is at its kind's threshold."""
    return judgement is not None and judgement.confidence >= JUDGEMENT_THRESHOLD[judgement.kind]


def below_minimum(judgement: KindJudged | None, amount: Decimal) -> bool:
    """Whether a one-off judgement sits on a payment below AI_ONE_OFF_MIN, where it never makes
    the payment one-off and is never asked about (§7.18 (n) 3)."""
    return (
        judgement is not None
        and judgement.kind is SpendingJudgementKind.ONE_OFF_PURCHASE
        and amount < AI_ONE_OFF_MIN
    )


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
    if code in RECURRING_CODES:
        return OneOffDecision(False, OneOffStep.CATEGORY)
    if judgement is not None and counts(judgement) and not below_minimum(judgement, amount):
        one_off = judgement.kind is SpendingJudgementKind.ONE_OFF_PURCHASE
        return OneOffDecision(one_off, OneOffStep.AI)
    if median_month is not None and amount >= SIZE_MIN and amount >= SIZE_FACTOR * median_month:
        return OneOffDecision(True, OneOffStep.SIZE)
    return OneOffDecision(False, OneOffStep.NONE)


def question(
    decision: OneOffDecision, judgement: KindJudged | None, amount: Decimal
) -> Question | None:
    """Zu prüfen's question on a payment (§7.18 (e) 5, amended by (n) 4), from its decision and
    its newest judgement: „Einmalig?“ for a one-off purchase below its threshold on a payment of
    at least AI_ONE_OFF_MIN that the size rule or nothing decided; „Ein Abo?“ for a
    subscription below its threshold that the size rule, nothing or its category decided; else
    None (a `running` judgement is never asked). Whether a person already answered the
    subscription's payee and interval is the caller's (services.judgements)."""
    if judgement is None or counts(judgement):
        return None
    if judgement.kind is SpendingJudgementKind.ONE_OFF_PURCHASE:
        asked = decision.step in (OneOffStep.SIZE, OneOffStep.NONE)
        return Question.ONE_OFF if asked and amount >= AI_ONE_OFF_MIN else None
    if judgement.kind is SpendingJudgementKind.SUBSCRIPTION:
        asked = decision.step in (OneOffStep.SIZE, OneOffStep.NONE, OneOffStep.CATEGORY)
        return Question.SUBSCRIPTION if asked else None
    return None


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
