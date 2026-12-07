"""The Plan row of Anlagen's ETF and Krypto cards (docs/phases/phase-10.md §7.14; mockups 33f
frames 1, 6–6c, 10c, 10d, 33g frames 1, 6, 6b, 33i frames 6, 6b): one kind against the
household's plan, in two parts.

- The return: the kind's money-weighted yearly return (GET /assets/performance) against the
  yearly rate the household typed for it (`value_change`). Met when the return is at least the
  rate; unknown when either is missing.
- The money: what was bought in the kind in each closed month the plan counts, against the
  adopted path's monthly amount times the kind's share of the split. The plan counts from the
  month of the day adopted when that day is the 1st, else from the month after (a month the
  plan was not in force for the whole of is not asked of it); the window is the last 12 of those
  months that are closed. Short when the window's sum is below its plan („Okt. fehlt“, the
  months below the plan named); a month above the plan makes up for one below („vollständig“,
  33g frame 6b).

Phase 10 §7.27 (b), D379 (33f frame 10c): with earlier adopted paths (`earlier`, oldest
first), each path counts the closed months from its first month up to the next path's; a path
counting none is left out. When an earlier path counts a month and every earlier one that does
has a split, `parts` lists each counting path (its kind's monthly amount at its own split) and
the long view (`total_*`) is their sum from `started`, the first part's day; otherwise it reads
as before. The card's window still counts from the newest path only. Pinned by
tests/fixtures/phase10/kind_plan_parts.yaml.

The word: „dahinter“ when the money is short or the return is below the rate, else „offen“
when the return or the rate is unknown, else „auf Kurs“. Pure; the reads are
services/kind_plan.py.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from hausbuch.schemas.portfolio import KindPlan, KindPlanMonth, KindPlanPart, PlanWord

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
HUNDRED = Decimal("100")
WINDOW = 12


@dataclass(frozen=True)
class EarlierPlan:
    """An adopted path before the one in force (§7.27 (b), D379)."""

    since: date  # its day adopted
    monthly: Decimal
    share: Decimal | None  # the kind's percent of its split; None: no split


@dataclass(frozen=True)
class KindPlanInputs:
    yearly_return: Decimal | None
    rate: Decimal | None  # typed, a fraction (0.07)
    monthly: Decimal | None  # the adopted path's monthly amount; None: no path
    share: Decimal | None  # the kind's percent of the split (80.0); None: no split
    since: date | None  # the path's day adopted
    closed: Sequence[str]  # every closed month ("YYYY-MM")
    bought: Mapping[str, Decimal]  # per month, what was bought in this kind
    earlier: Sequence[EarlierPlan] = ()  # §7.27 (b): the paths before this one, oldest first


def kind_monthly(monthly: Decimal, share: Decimal) -> Decimal:
    """What the plan asks of one kind a month: the adopted path's monthly amount times the
    kind's percent of the split, to the cent (33g frame 10: „80 % von 1.500 €“ = 1.200 €)."""
    return (monthly * share / HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP)


def by_hand(kind_planned: Decimal, plans: Decimal) -> Decimal:
    """What is left to pay in by hand a month (33g frame 10, „Per Hand im Monat“): the kind's
    plan less its savings plans' monthly sum; negative when the savings plans send more."""
    return kind_planned - plans


def first_month(since: date) -> str:
    """The first month the plan asks money of: the month adopted if adopted on its 1st."""
    if since.day == 1:
        return since.strftime("%Y-%m")
    year, month = (since.year + 1, 1) if since.month == 12 else (since.year, since.month + 1)
    return f"{year:04d}-{month:02d}"


def kind_plan(i: KindPlanInputs) -> KindPlan | None:
    """None when there is neither a typed rate nor a plan's money for the kind."""
    rate_met = None if i.yearly_return is None or i.rate is None else i.yearly_return >= i.rate
    has_money = i.monthly is not None and i.share is not None and i.since is not None
    if i.rate is None and not has_money:
        return None
    plan = KindPlan(
        word=PlanWord.OPEN,
        yearly_return=i.yearly_return,
        rate=i.rate,
        rate_met=rate_met,
    )
    short = False
    if has_money:
        assert i.monthly is not None and i.share is not None and i.since is not None
        per_month = kind_monthly(i.monthly, i.share)
        start = first_month(i.since)
        counted = sorted(m for m in i.closed if m >= start)
        window = counted[-WINDOW:]
        months = [_month(m, per_month, i.bought.get(m, ZERO)) for m in window]
        planned = sum((m.planned for m in months), ZERO)
        paid = sum((m.paid for m in months), ZERO)
        complete = paid >= planned
        short = not complete
        update: dict[str, object] = {
            "monthly": i.monthly,
            "share": i.share,
            "since": i.since,
            "first_month": start,
            "months": months,
            "planned": planned,
            "paid": paid,
            "over": sum((m.difference for m in months if m.difference > 0), ZERO),
            "under": sum((-m.difference for m in months if m.difference < 0), ZERO),
            "complete": complete,
            "missing": [] if complete else [m.month for m in months if m.difference < 0],
        }
        parts = _parts(i, per_month, start)
        if parts is not None:
            update["parts"] = parts
            update["started"] = parts[0].since
            update["total_months"] = sum(p.months for p in parts)
            update["total_planned"] = sum((p.planned for p in parts), ZERO)
            update["total_paid"] = sum((p.paid for p in parts), ZERO)
        elif len(counted) > len(window):
            update["total_months"] = len(counted)
            update["total_planned"] = per_month * len(counted)
            update["total_paid"] = sum((i.bought.get(m, ZERO) for m in counted), ZERO)
        plan = plan.model_copy(update=update)
    if short or rate_met is False:
        word = PlanWord.BEHIND
    elif rate_met is None:
        word = PlanWord.OPEN
    else:
        word = PlanWord.ON_TRACK
    return plan.model_copy(update={"word": word})


def _parts(i: KindPlanInputs, per_month: Decimal, start: str) -> list[KindPlanPart] | None:
    """§7.27 (b): each path's part of the closed months, None when no earlier path counts a
    month or one that does has no split."""
    assert i.since is not None
    paths = [(p.since, p.monthly, p.share) for p in i.earlier]
    starts = [first_month(since) for since, _, _ in paths] + [start]
    parts: list[KindPlanPart] = []
    earlier_counts = False
    for n, (since, monthly, share) in enumerate([*paths, (i.since, None, None)]):
        end = starts[n + 1] if n + 1 < len(starts) else None
        months = [m for m in i.closed if m >= starts[n] and (end is None or m < end)]
        if not months:
            continue
        last = n == len(paths)
        if not last:
            earlier_counts = True
            if share is None:
                return None
            assert monthly is not None
            kind = kind_monthly(monthly, share)
        else:
            kind = per_month
        paid = sum((i.bought.get(m, ZERO) for m in months), ZERO)
        parts.append(
            KindPlanPart(
                since=since,
                first_month=starts[n],
                months=len(months),
                monthly=kind,
                planned=kind * len(months),
                paid=paid.quantize(CENT, rounding=ROUND_HALF_UP),
            )
        )
    return parts if earlier_counts else None


def _month(month: str, planned: Decimal, paid: Decimal) -> KindPlanMonth:
    paid = paid.quantize(CENT, rounding=ROUND_HALF_UP)
    return KindPlanMonth(month=month, planned=planned, paid=paid, difference=paid - planned)
