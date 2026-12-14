"""The household's net worth on a day (docs/phases/phase-6.md D167 (4), D176 (5), §9; fixture
tests/fixtures/phase6/net_worth.yaml). Pure: services/net_worth.py reads the stored rows and
the Anlagen overview's valuations and hands them here. Built in phase 6 step 6.

- `class_of(kind)`: the bar's class (mockup 07) by the account's kind, never by the asset's:
  a bank account is Bank, a depot (its funds and its cash) Depot, an exchange or a wallet
  (its coins and the EUR it holds) Krypto, a credit card's balance Verbindlichkeiten (D176
  (5)); the property's estimate is Immobilie and its loans Verbindlichkeiten.
- `bank_balance(anchor, anchor_on, lines, through)`: the anchor plus the lines (those not
  excluded as duplicates) booked after the anchor day up to and including `through`, the sum
  `rules.statements.window_sums` reconciles. The service caps `through` at the last day a
  reconciled import covers (D167 (4): the last reconciled balance on or before the day).
- `loan_balance(schedule, principal, disbursed_on, on)`: what is owed on `on` by the
  repayment schedule: nothing before the payout, the principal until the first payment is
  due, then the closing balance of the last payment due on or before `on` (phase 4's
  convention, rules/performance/synthesize.py, by day instead of by year).
- `split(amount, shares)`: one figure split to the owners to the cent, the parts summing to
  the figure: each owner gets the cents of amount × share rounded down, and the cents left
  over go one each to the largest remainders (ties by the owner's sort key). An exact split
  (the fixture's 1/2 of an even amount) is unchanged.
- `totals(parts, owners)`: Σ per class, per owner and in all; a part whose account has no
  shares counts in its class and the total but in no owner, and is reported as unassigned.
  A part without a value (not valued: no price, past its reconciled date) counts nowhere.
- `month_end_codes(as_of, today)`: which month-ends may be stored (phase 9 D241, amending
  D167 (5)): any closed month-end from 31 Jan 2026 on (the bank history starts on 1 Jan
  2026, design §10) up to the last one before `today`, not only the last one.
- `in_transit(paid_on, opened_on, through, receiver_history, linked=)`: phase 6 D292 (3),
  whether a booked transfer to an own account counts as „unterwegs zu <Konto>“ on a day.
- `transit_counted(amounts, card_balance)`: D292 amended (a), what each transfer in transit
  to one account counts; a credit card takes them only up to its known debt.
- `tab_totals(lines)`: phase 10 §7.6 Konten (2), Σ per Konten tab of the account and position
  lines by the account's kind (both bank kinds one tab), so the page never adds them up.
- `account_parts(lines)`: phase 10 §7.13 (a), D313, the same lines per account and per tab
  split into balance, positions and money in transit, each part's `value_eur` the tab's sum.
"""

from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
from uuid import UUID

from hausbuch.rules.errors import (
    NET_WORTH_MONTH_END_BEFORE_HISTORY,
    NET_WORTH_MONTH_END_NOT_CLOSED,
    NET_WORTH_NOT_MONTH_END,
)
from hausbuch.schemas.enums import AccountKind
from hausbuch.schemas.household import NetWorthClass
from hausbuch.schemas.loan import ScheduleEntry
from hausbuch.schemas.net_worth import AccountParts, AccountTab, NetWorthLine, NetWorthLineKind

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
FIRST_MONTH_END = date(2026, 1, 31)  # the household's bank history starts on 1 Jan 2026

_CLASS_OF_KIND = {
    AccountKind.BANK_CURRENT: NetWorthClass.BANK,
    AccountKind.BANK_SAVINGS: NetWorthClass.BANK,
    AccountKind.DEPOT: NetWorthClass.DEPOT,
    AccountKind.EXCHANGE: NetWorthClass.CRYPTO,
    AccountKind.WALLET: NetWorthClass.CRYPTO,
    AccountKind.CREDIT_CARD: NetWorthClass.LIABILITIES,
}
if set(_CLASS_OF_KIND) != set(AccountKind):  # pragma: no cover
    raise RuntimeError("every account kind needs a net worth class")

_TAB_OF_KIND = {
    AccountKind.BANK_CURRENT: AccountTab.BANK,
    AccountKind.BANK_SAVINGS: AccountTab.BANK,
    AccountKind.CREDIT_CARD: AccountTab.CARD,
    AccountKind.DEPOT: AccountTab.DEPOT,
    AccountKind.EXCHANGE: AccountTab.EXCHANGE,
    AccountKind.WALLET: AccountTab.WALLET,
}
if set(_TAB_OF_KIND) != set(AccountKind):  # pragma: no cover
    raise RuntimeError("every account kind needs a Konten tab")


def class_of(kind: AccountKind) -> NetWorthClass:
    return _CLASS_OF_KIND[kind]


def tab_of(kind: AccountKind) -> AccountTab:
    return _TAB_OF_KIND[kind]


def tab_totals(lines: Iterable[tuple[AccountKind, Decimal | None]]) -> dict[AccountTab, Decimal]:
    """Σ per Konten tab of (account kind, value) of the account and position lines, in the
    tabs' order. A tab appears once one of its lines does; a line without a value (not
    valued) counts nowhere, as in `totals`."""
    sums: dict[AccountTab, Decimal] = {}
    for kind, value in lines:
        tab = _TAB_OF_KIND[kind]
        sums[tab] = sums.get(tab, ZERO) + (value if value is not None else ZERO)
    return {tab: sums[tab] for tab in AccountTab if tab in sums}


def _add(
    a: tuple[Decimal, Decimal, Decimal], b: tuple[Decimal, Decimal, Decimal]
) -> tuple[Decimal, Decimal, Decimal]:
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def account_parts(
    lines: Iterable[NetWorthLine],
) -> tuple[dict[UUID, AccountParts], dict[AccountTab, AccountParts]]:
    """Per account and per Konten tab, the account and position lines `tab_totals` sums, split
    into the balance (account lines, no money in transit), the positions and the money in
    transit; `value_eur` their sum, so a tab's equals its `tab_totals` figure (the same lines:
    an account kind set). A line without a value counts nowhere. An account or tab
    appears once one of its lines does; tabs in their order."""
    zero = (ZERO, ZERO, ZERO)
    by_account: dict[UUID, tuple[Decimal, Decimal, Decimal]] = {}
    by_tab: dict[AccountTab, tuple[Decimal, Decimal, Decimal]] = {}
    for line in lines:
        if line.kind not in (NetWorthLineKind.ACCOUNT, NetWorthLineKind.POSITION):
            continue
        if line.account_kind is None:
            continue
        value = line.value_eur if line.value_eur is not None else ZERO
        if line.kind is NetWorthLineKind.POSITION:
            part = (ZERO, value, ZERO)
        elif line.in_transit:
            part = (ZERO, ZERO, value)
        else:
            part = (value, ZERO, ZERO)
        if line.account_id is not None:
            by_account[line.account_id] = _add(by_account.get(line.account_id, zero), part)
        tab = _TAB_OF_KIND[line.account_kind]
        by_tab[tab] = _add(by_tab.get(tab, zero), part)

    def parts(sums: tuple[Decimal, Decimal, Decimal]) -> AccountParts:
        balance, positions, transit = sums
        return AccountParts(
            value_eur=balance + positions + transit,
            balance_eur=balance,
            positions_eur=positions,
            in_transit_eur=transit,
        )

    return (
        {account: parts(sums) for account, sums in by_account.items()},
        {tab: parts(by_tab[tab]) for tab in AccountTab if tab in by_tab},
    )


def bank_balance(
    anchor: Decimal, anchor_on: date, lines: Iterable[tuple[date, Decimal]], through: date
) -> Decimal:
    """The balance at the end of `through` from (booking day, amount) of the account's lines
    not excluded as duplicates. The anchor is the balance at the end of its day, so the
    anchor day's own lines are in it already."""
    total = anchor
    for booking_date, amount in lines:
        if anchor_on < booking_date <= through:
            total += amount
    return total.quantize(CENT)


def loan_balance(
    entries: Sequence[ScheduleEntry], principal: Decimal, disbursed_on: date, on: date
) -> Decimal:
    if on < disbursed_on:
        return ZERO
    due = [e for e in entries if e.due_on <= on]
    if not due:
        return principal
    return max(due, key=lambda e: e.number).closing_balance


def split[K: Hashable](amount: Decimal, shares: Mapping[K, Fraction]) -> dict[K, Decimal]:
    """`shares` sum to 1 (account_ownership's rule, D157); amount has two places."""
    if not shares:
        return {}
    if sum(shares.values()) != 1:
        raise ValueError("the shares sum to 1")
    cents = int((amount / CENT).to_integral_value())
    exact = {owner: cents * share for owner, share in shares.items()}
    parts = {owner: value.numerator // value.denominator for owner, value in exact.items()}
    left = cents - sum(parts.values())
    by_remainder = sorted(exact, key=lambda o: (-(exact[o] - parts[o]), str(o)))
    for owner in by_remainder[:left]:
        parts[owner] += 1
    return {owner: (Decimal(c) * CENT).quantize(CENT) for owner, c in parts.items()}


@dataclass(frozen=True)
class Part[K: Hashable]:
    """One figure of the net worth: an account's balance, a position, the property's
    estimate or a loan's balance (negative). `value` None: not valued, counted nowhere."""

    net_worth_class: NetWorthClass
    value: Decimal | None
    shares: Mapping[K, Fraction] = field(default_factory=dict)
    ref: object = None  # the caller's key (the account, for the unassigned list)


@dataclass
class Totals[K: Hashable]:
    total: Decimal
    by_class: dict[NetWorthClass, Decimal]
    by_owner: dict[K, Decimal]
    unassigned: list[object]
    unvalued: int


def totals[K: Hashable](parts: Iterable[Part[K]], owners: Iterable[K]) -> Totals[K]:
    by_class = dict.fromkeys(NetWorthClass, ZERO)
    by_owner: dict[K, Decimal] = dict.fromkeys(owners, ZERO)
    unassigned: list[object] = []
    unvalued = 0
    for part in parts:
        if part.value is None:
            unvalued += 1
            continue
        by_class[part.net_worth_class] += part.value
        if not part.shares:
            if part.ref not in unassigned:
                unassigned.append(part.ref)
            continue
        for owner, amount in split(part.value, part.shares).items():
            by_owner[owner] = by_owner.get(owner, ZERO) + amount
    return Totals(
        total=sum(by_class.values(), ZERO),
        by_class=by_class,
        by_owner=by_owner,
        unassigned=unassigned,
        unvalued=unvalued,
    )


def in_transit(
    paid_on: date,
    opened_on: date,
    through: date,
    receiver_history: date | None,
    *,
    linked: bool,
) -> bool:
    """Phase 6 D292 (3), 22 Nov 2026: whether a booked transfer from an own account to another
    own account counts in the net worth as money „unterwegs zu <Konto>“ on a day.

    `paid_on` is the debit's booking day on the sending account, `opened_on` and `through`
    that account's anchor day and the last day its balance counts on that day (bank_balance),
    `receiver_history` the day the receiving account's imported history reaches (the history
    end of D162 amended (9); None when it has none), `linked` whether the debit is a leg of a
    current transfer link. It counts when the sending balance holds the debit (the anchor day
    before it, `through` on or after it) and the receiver's history ends before the payment's
    day, so neither account counts the money; then once, on the receiving account. A linked
    debit never counts: its counterpart is booked, so the receiving account holds it (a
    depot's or card's credit can be booked up to three banking days before the debit, D162).
    A receiver without any history never counts: nothing says the money reached an account
    the app follows."""
    if linked or receiver_history is None:
        return False
    if not opened_on < paid_on <= through:
        return False
    return receiver_history < paid_on


def exchange_history_end(export_reaches: date | None, last_movement: date | None) -> date | None:
    """Phase 6 D708, 15 Dec 2026: the day an exchange's history reaches, read as `in_transit`'s
    `receiver_history` for money sent to it. An exchange has no statement lines; its history
    comes from the exports the person uploads: `export_reaches` is the Berlin day of the latest
    `last_at` of its reconciled movement imports, `last_movement` the Berlin day of its latest
    confirmed, current movement. The later of the two, so a deposit the net worth already
    counts on the exchange (a confirmed movement of an export whose balances are still
    unchecked) is never counted a second time in transit; None when it has neither, and then
    nothing is in transit to it."""
    days = [day for day in (export_reaches, last_movement) if day is not None]
    return max(days) if days else None


def transit_counted(amounts: Sequence[Decimal], card_balance: Decimal | None) -> list[Decimal]:
    """Phase 6 D292 amended (a), 23 Nov 2026: what each transfer in transit to one receiving
    account counts, `amounts` (positive) in payment order. Any receiver but a credit card
    (`card_balance` None) takes each in full. A credit card takes them only until its balance
    line (`card_balance`, negative for a debt) plus them reaches 0: a card more than one
    statement behind would otherwise count every later payment, and money that paid charges
    on a statement not yet in the app would turn the card into an asset. The payment that
    crosses 0 counts in part, the later ones 0; a card already at or above 0 takes nothing."""
    if card_balance is None:
        return list(amounts)
    room = max(-card_balance, Decimal("0"))
    out = []
    for amount in amounts:
        take = min(amount, room)
        out.append(take)
        room -= take
    return out


def paid_out(
    credited_on: date,
    opened_on: date,
    through: date,
    sender_history: date | None,
    *,
    linked: bool,
) -> bool:
    """Phase 10 §7.47 11 (D644, amends phase 6 D292 (3)), 11 Dec 2026: whether a booked
    transfer credit from an own depot counts in the net worth as money „von <Depot>
    ausgezahlt, Auszug folgt“, taken off the depot. The mirror of `in_transit`, the roles
    turned: `credited_on` is the credit's booking day on the receiving account, `opened_on` and
    `through` that account's anchor day and the last day its balance counts (bank_balance),
    `sender_history` the day the depot's imported history reaches. It counts when the
    receiving balance holds the credit while the depot's history ends before the credit's day,
    so both would count the money; a linked credit never counts (the depot's debit is booked),
    nor one from a depot without any history (its value reads nothing of its own)."""
    return in_transit(credited_on, opened_on, through, sender_history, linked=linked)


def payouts_booked(
    payouts: Sequence[tuple[date, Decimal]], debits: Sequence[tuple[date, Decimal]]
) -> list[bool]:
    """Phase 10 §7.47 11 (D644 amended, 11 Dec 2026): per payout of one depot (its credit's
    booking day on the receiving account and its euros, positive, in payment order) whether
    the depot's own history already holds its cash-out: a debit of the depot (`debits`: its
    day and its euros, positive) of the same euros booked on the credit's day or up to the
    transfer window's three banking days before it (rules.matching.transfer_window_end, read
    backwards). Its value then already lacks the money, so the payout is not taken off again.
    Each debit stands for one payout only, the earliest that can take it."""
    from hausbuch.rules.matching import TRANSFER_WINDOW_BANKING_DAYS, subtract_banking_days

    free = sorted(debits)
    out = []
    for day, amount in payouts:
        earliest = subtract_banking_days(day, TRANSFER_WINDOW_BANKING_DAYS)
        hit = next(
            (i for i, (d, a) in enumerate(free) if a == amount and earliest <= d <= day), None
        )
        if hit is not None:
            free.pop(hit)
        out.append(hit is not None)
    return out


def payout_counted(amounts: Sequence[Decimal], depot_value: Decimal) -> list[Decimal]:
    """Phase 10 §7.47 11 (D644): what each payout of one depot takes off its value, `amounts`
    (positive) in payment order: each in full until the depot's value (its other lines'
    sum) reaches 0, the one crossing 0 in part, the later ones 0. A depot at or below 0 gives
    nothing, so a payout never makes a depot a debt."""
    room = max(depot_value, Decimal("0"))
    out = []
    for amount in amounts:
        take = min(amount, room)
        out.append(take)
        room -= take
    return out


__all__ = [
    "Part",
    "Totals",
    "bank_balance",
    "class_of",
    "in_transit",
    "paid_out",
    "payout_counted",
    "payouts_booked",
    "transit_counted",
    "loan_balance",
    "split",
    "totals",
]


def month_end_codes(as_of: date, today: date) -> list[str]:
    """Why `as_of` cannot be stored as a month-end on `today` (both Berlin days), empty when
    it can: it must be a month's last day, not before FIRST_MONTH_END, and before today's
    month (a month still running has no month-end yet)."""
    if (as_of + timedelta(days=1)).day != 1:
        return [NET_WORTH_NOT_MONTH_END]
    if as_of < FIRST_MONTH_END:
        return [NET_WORTH_MONTH_END_BEFORE_HISTORY]
    if as_of >= today.replace(day=1):
        return [NET_WORTH_MONTH_END_NOT_CLOSED]
    return []
