"""Transfers between own accounts and the Haushalt month (docs/phases/phase-6.md §12, D162).

- GET /transfers?month=: the current links with a leg booked in the month.
- GET /transfers/open: every leg that waits for a person (transfer.ambiguous, a fit not yet
  written, or transfer.unmatched_leg once its three banking days have passed).
- POST /transfers: a link by hand (matched_by user). 404 for an unknown leg, 409 when a leg
  is linked already, 422 transfer.legs_invalid for two legs that are no transfer. With
  rebook, a leg booked otherwise and tied to the other by an own IBAN is first re-booked as a
  transfer by the person's answer (D176 (4)); 422 transfer.legs_invalid for one not tied.
- POST /transfers/{id}/unlink: replace a wrong link by the one the user picks. 404, 409 when
  it was replaced already or a leg of the replacement is linked.
- POST /transfers/{id}/release: „Verknüpfung lösen“ (phase 7 D261, review fixes 16 Nov 2026):
  ends a coin link the app wrote from a learned exchange address or withdrawal pair, or a
  person's „An eigene Wallet“ (its written deposit ended), the legs back to proposed and the
  learned row forgotten. 404; 409 for a link proven by its hash, any
  other link, or one no longer current.
- POST /transfers/own-wallet-deposit: „An eigene Wallet“ (phase 7 D181 (c) amended 16 Nov
  2026): an exchange's withdrawal to BNB Smart Chain booked to an own address there, the
  deposit written by the app. 404, 409, 422 transfer.legs_invalid.
- POST /returns: „Als Rücküberweisung verbuchen“ (D162 amended (7)): a credit on a private
  account that returns an earlier debit of it, both booked as transfer parts by the person's
  answer and linked to each other. 404 for an unknown line, 409 when either is linked to
  another, 422 transfer.return_invalid for two lines that are no returned payment.
- GET /household/cashflow?month=: the Haushalt screen, confirmed allocations only.
- GET /household/differences?month= (phase 10 §7.13 (b) 2, D314): „Was diesen Monat anders
  ist“ for the chosen month, per spending code against its mean over the closed months
  before it; the month in progress names only what is above its mean. 422
  health.range_invalid for a month before January 2026 or after the one running today.
- GET /household/lines?month=&category= (§7.13 (b) 2, 3): the payments counted under one
  spending code in the month, signed as spending, with their sum and the sum less those
  marked one-off. 422 as above.
- POST /transactions/{id}/private-costs: a property bill paid from a private account (D161
  path 2): the card's private_cost rows recorded; the bill's current rows unchanged when it
  has them already. 404 for a line that is no private property-cost payment with a bill.
- POST /transactions/{id}/private-costs/year: the bill's private_cost rows moved to the year
  the confirmed private line paid them (D161 (1), D143's rule). 404 as above.
- GET /household/recurring (phase 10 §7.9 (b), D296): the recurring payments as of today
  (Berlin), the shown ones and those marked „kein Abo“; each series with its `source`
  (`code`, or `ai` for a subscription the AI recognised, §7.18 (f) 3, D335) and the AI's
  `reason`.
- GET /household/one-off-marks?transaction_id= (§7.12 (b), §7.18 (i)): the parts of a payment
  that may be marked today, each with its mark, the decision (one-off or not and the step of
  rules/health/one_offs that decided) and the AI's judgement; empty for any other payment
  (the panel then shows no button).
- GET /household/one-offs?month=&span= (§7.18 (i), frame 14; `span=year`, (n) 7: the year's
  through the month): the month's one-off payments, each
  with its source (`mark`, `ai`, `size`) and the AI's reason, their total, and the payments a
  person set back to normal (frame 19).
- GET /household/one-off-codes went with the switch „Was als einmalig zählt“ (§7.18 (f) 2).
- POST /household/one-off-marks {allocation_id, answer}: „Als einmalig markieren“
  (`one_off`), „Doch normal zählen“ (`regular`) or back to the app's decision (`auto`,
  §7.18 (g)) on a payment's detail panel: a confirmed private payment counted as spending,
  booked up to today; 201 with the stored answer; 404 for any other allocation. The newest
  answer counts.
- POST /household/payee-marks {allocation_id, answer} (§7.18 (g)): „Doch normal zählen“
  (`payee_regular`: regular on the payment and on its payee) or „wieder automatisch
  erkennen“ (`payee_auto`: auto on the payment, payee_auto on its payee); the payee key is
  read by the server from the allocation; 201 with the payee's stored answer; 404 as above.
- POST /household/subscription-marks {allocation_id} (§7.18 (f) 3, amended 5 Dec 2026): „Ja,
  ein Abo“ on a payment: `shown` on its payee key and its judgement's interval, both read by
  the server; 201 with the stored answer; 404 as above, for a payment that names no payee or
  whose newest judgement is not a subscription.
- POST /household/payee-names {key | allocation_id, name} (phase 10 §7.55 3, D660): a
  member's name for a payee group, or the AI's confirmed by sending it; 201 with the stored
  name under the group's key; 404 for a key or payment no group of the spending holds. GET
  /household/recurring carries each series' and payment's name (`name`, `name_source`).
- POST /household/recurring-marks {key, interval, answer}: „kein Abo“ (`hidden`) or „Wieder
  anzeigen“ (`shown`) on a series; 201 with the stored answer.
"""

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import Query, Response

from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.health import CategoryDifferences, CategoryLines, MonthLines
from hausbuch.schemas.household import (
    HouseholdCashflow,
    OpenTransfer,
    OwnWalletDepositCreate,
    ReturnedPaymentCreate,
    TransferLink,
    TransferLinkRequest,
    TransferLinkView,
    TransferUnlinkBody,
)
from hausbuch.schemas.judgement import (
    MonthOneOffs,
    OneOffSpan,
    PayeeMarkRequest,
    SubscriptionMarkRequest,
)
from hausbuch.schemas.recurring import (
    OneOffMarkRequest,
    PayeeNameRead,
    PayeeNameSet,
    PaymentOneOff,
    RecurringPayments,
    SeriesMarkRequest,
    SpendingMarkRecorded,
)
from hausbuch.schemas.tax import TaxInput
from hausbuch.services import (
    household,
    household_differences,
    judgements,
    payee_names,
    property_costs,
    returns,
    spending_marks,
    transfers,
)
from hausbuch.services.documents import LOCAL_TIME_ZONE

from ..deps import Cmd, SettingsDep, domain_router

router = domain_router()

Month = Annotated[str, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]


@router.get("/transfers")
def transfers_list(month: Month, cmd: Cmd) -> list[TransferLinkView]:
    start, end = household.month_bounds(month)
    return cmd.read(transfers.list_links, start=start, end=end)


@router.get("/transfers/open")
def transfers_open(cmd: Cmd) -> list[OpenTransfer]:
    return cmd.read(transfers.open_transfers, datetime.now(LOCAL_TIME_ZONE).date())


@router.post("/transfers", status_code=201)
def transfer_link(body: TransferLinkRequest, cmd: Cmd, settings: SettingsDep) -> TransferLink:
    return cmd.run(transfers.link_by_hand, body, iban_key=settings.iban_hmac_key)


@router.post("/transfers/{link_id}/release", status_code=204)
def transfer_release(link_id: UUID, cmd: Cmd) -> Response:
    """„Verknüpfung lösen“ (phase 7 D261): ends a coin link the app wrote from a learned
    exchange address or withdrawal pair, reopens both legs and forgets what produced it. 404,
    409 for a hash link, a person's link or any other link, or one no longer current."""
    cmd.run(transfers.release, link_id)
    return Response(status_code=204)


@router.post("/transfers/own-wallet-deposit", status_code=201)
def transfer_own_wallet_deposit(body: OwnWalletDepositCreate, cmd: Cmd) -> TransferLink:
    """„An eigene Wallet“ (phase 7 D181 (c) amended 16 Nov 2026): an exchange's withdrawal to a
    balance-only chain (BNB Smart Chain) booked to an own address there: the app writes the
    deposit (the withdrawal less its fee), links it (matched_by user) and confirms both legs;
    `learned` when the remember box taught the pair. 404, 409 when linked already or being
    answered, 422 transfer.legs_invalid for a withdrawal or address it does not apply to."""
    return cmd.run(transfers.own_wallet_deposit, body)


@router.post("/transfers/{link_id}/unlink", status_code=201)
def transfer_unlink(link_id: UUID, body: TransferUnlinkBody, cmd: Cmd) -> TransferLink:
    """The replacing link (the old row names it in superseded_by)."""
    return cmd.run(transfers.unlink, link_id, body.replacement)


@router.post("/returns", status_code=201)
def returned_payment(body: ReturnedPaymentCreate, cmd: Cmd, settings: SettingsDep) -> TransferLink:
    """The link joining the debit and the credit that returned it (matched_by user)."""
    return cmd.run(returns.book_return, body, iban_key=settings.iban_hmac_key)


@router.get("/household/cashflow")
def household_cashflow(month: Month, cmd: Cmd) -> HouseholdCashflow:
    return cmd.read(household.cashflow, month)


@router.get("/household/differences")
def household_differences_month(month: Month, cmd: Cmd) -> CategoryDifferences:
    return cmd.read(
        household_differences.month_category_differences,
        month,
        datetime.now(LOCAL_TIME_ZONE).date(),
    )


@router.get("/household/lines")
def household_category_lines(month: Month, category: AllocationCategory, cmd: Cmd) -> CategoryLines:
    return cmd.read(
        household_differences.category_lines,
        month,
        category,
        datetime.now(LOCAL_TIME_ZONE).date(),
    )


@router.get("/household/month-lines")
def household_month_lines(month: Month, cmd: Cmd) -> MonthLines:
    """Phase 10 §7.21 (d), D347: every code's /household/lines in one read."""
    return cmd.read(household_differences.month_lines, month, datetime.now(LOCAL_TIME_ZONE).date())


@router.get("/household/recurring")
def household_recurring(cmd: Cmd) -> RecurringPayments:
    return cmd.read(payee_names.recurring_named, datetime.now(LOCAL_TIME_ZONE).date())


@router.get("/household/one-off-marks")
def household_payment_one_offs(transaction_id: UUID, cmd: Cmd) -> list[PaymentOneOff]:
    return cmd.read(
        judgements.payment_one_offs, datetime.now(LOCAL_TIME_ZONE).date(), transaction_id
    )


@router.get("/household/one-offs")
def household_month_one_offs(
    month: Month, cmd: Cmd, span: OneOffSpan = OneOffSpan.MONTH
) -> MonthOneOffs:
    return cmd.read(judgements.month_one_offs, month, datetime.now(LOCAL_TIME_ZONE).date(), span)


@router.post("/household/payee-marks", status_code=201)
def household_payee_mark(body: PayeeMarkRequest, cmd: Cmd) -> SpendingMarkRecorded:
    return cmd.run(spending_marks.record_payee, body, datetime.now(LOCAL_TIME_ZONE).date())


@router.post("/household/one-off-marks", status_code=201)
def household_one_off_mark(body: OneOffMarkRequest, cmd: Cmd) -> SpendingMarkRecorded:
    return cmd.run(spending_marks.record_one_off, body, datetime.now(LOCAL_TIME_ZONE).date())


@router.post("/household/subscription-marks", status_code=201)
def household_subscription_mark(body: SubscriptionMarkRequest, cmd: Cmd) -> SpendingMarkRecorded:
    return cmd.run(spending_marks.record_subscription, body, datetime.now(LOCAL_TIME_ZONE).date())


@router.post("/household/payee-names", status_code=201)
def household_payee_name(body: PayeeNameSet, cmd: Cmd) -> PayeeNameRead:
    return cmd.run(payee_names.set_name, body)


@router.post("/household/recurring-marks", status_code=201)
def household_recurring_mark(body: SeriesMarkRequest, cmd: Cmd) -> SpendingMarkRecorded:
    return cmd.run(spending_marks.record_series, body)


@router.post("/transactions/{transaction_id}/private-costs")
def private_costs_record(transaction_id: UUID, cmd: Cmd) -> list[TaxInput]:
    """The bill's current private_cost rows after the card's „Übernehmen“."""
    return cmd.run(property_costs.record_proposed, transaction_id)


@router.post("/transactions/{transaction_id}/private-costs/year")
def private_costs_year(transaction_id: UUID, cmd: Cmd) -> list[TaxInput]:
    """The bill's current private_cost rows, in the year the line paid them."""
    return cmd.run(property_costs.count_in_year_paid, transaction_id)
