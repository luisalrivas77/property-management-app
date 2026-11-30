"""The net worth card's panel on Übersicht (docs/phases/phase-10.md §7.14, mockup 33h): today's
net worth as parts that add up to it, and where a month-end's value change came from per kind.
Pure functions over figures the services read; outside rules/health/ and rules/plan/, so
`rule_version()` and every stored row stay as they are.

Step 1 („Was ihr habt“): „Eure Anlagen“ is the Anlagen tab's total less the depots the
household counts in its reserve (their value as that tab counts it), „Reserve“ the reserve's
amount, and „Übrige Konten und Schulden“ whatever is left, so the three add up to the net worth
to the cent.

A month-end's value change (frame 3, step 2): a depot's or crypto's change between the two
stored month-ends less the money moved into that kind during the month (every payment in or out
of its portfolios, as GET /assets/performance reads them: two own portfolios of one kind net
out), the property's the change of its estimate only. When a payment has no euros, a portfolio
starts inside the month, or a property's estimate is in one month-end only, the kinds cannot be
read and the change is shown as its total only.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from hausbuch.schemas.household import NetWorthClass
from hausbuch.schemas.net_worth import (
    NetWorth,
    NetWorthKindChange,
    NetWorthKindGap,
    NetWorthLineKind,
    NetWorthMonthKinds,
)

ZERO = Decimal("0.00")

# The kinds a value change is split into, in the panel's order (ETF, Krypto, Wohnung).
KINDS: tuple[NetWorthClass, ...] = (
    NetWorthClass.DEPOT,
    NetWorthClass.CRYPTO,
    NetWorthClass.PROPERTY,
)


@dataclass(frozen=True)
class Flow:
    """A payment in (+) or out (−) of one portfolio of a kind (PortfolioFlow): its day, its
    euros (None: no price that day) and whether it is the portfolio's start value."""

    on: date
    amount: Decimal | None
    start: bool = False


@dataclass(frozen=True)
class Parts:
    investments: Decimal
    other: Decimal


def parts(
    total: Decimal,
    assets_total: Decimal,
    reserve_depot_values: Iterable[Decimal],
    reserve: Decimal | None,
) -> Parts:
    """„Eure Anlagen“ = `assets_total` less the reserve's depots; the rest after the reserve
    (None counts as no row) is „Übrige Konten und Schulden“."""
    investments = assets_total - sum(reserve_depot_values, ZERO)
    return Parts(investments=investments, other=total - investments - (reserve or ZERO))


def _estimates(figure: NetWorth) -> dict[UUID | None, Decimal]:
    """Each property's estimate on a month-end (D86); the price paid before the handover
    (D265) is no estimate."""
    out: dict[UUID | None, Decimal] = {}
    for line in figure.lines:
        if line.kind is NetWorthLineKind.PROPERTY and line.estimate and line.value_eur is not None:
            out[line.property_id] = out.get(line.property_id, ZERO) + line.value_eur
    return out


def _has_property(figure: NetWorth) -> bool:
    return any(line.kind is NetWorthLineKind.PROPERTY for line in figure.lines)


def month_kinds(
    before: NetWorth,
    after: NetWorth,
    flows: Mapping[NetWorthClass, Sequence[Flow]],
    value_change: Decimal | None,
) -> NetWorthMonthKinds:
    """The value change of the month-end `after` (the month-end `before` being the one directly
    before it) per kind. `flows`: every payment in or out of the depots (DEPOT) and of the
    exchanges and wallets (CRYPTO). `value_change`: the series' `other` (change − saved), None
    while the month has no saved figure; the kinds are then not split either."""
    out = NetWorthMonthKinds(month_end=after.on, value_change=value_change)
    if value_change is None:
        return out
    changes: list[NetWorthKindChange] = []
    for kind in (NetWorthClass.DEPOT, NetWorthClass.CRYPTO):
        inside = [f for f in flows.get(kind, ()) if before.on < f.on <= after.on]
        if any(f.start for f in inside):
            return out.model_copy(update={"gap": NetWorthKindGap.STARTED})
        if any(f.amount is None for f in inside):
            return out.model_copy(update={"gap": NetWorthKindGap.UNPRICED})
        start = before.by_class.get(kind, ZERO)
        end = after.by_class.get(kind, ZERO)
        if start == 0 and end == 0 and not inside:
            continue  # the household holds none of this kind
        moved = sum((f.amount for f in inside if f.amount is not None), ZERO)
        changes.append(NetWorthKindChange(kind=kind, change=end - start - moved))
    if _has_property(before) or _has_property(after):
        then, now = _estimates(before), _estimates(after)
        if then.keys() != now.keys():
            return out.model_copy(update={"gap": NetWorthKindGap.HANDOVER})
        change = sum(now.values(), ZERO) - sum(then.values(), ZERO)
        changes.append(NetWorthKindChange(kind=NetWorthClass.PROPERTY, change=change))
    rest = value_change - sum((c.change for c in changes), ZERO)
    return out.model_copy(update={"kinds": changes, "rest": rest})
