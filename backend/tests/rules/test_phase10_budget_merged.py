"""Phase 10 §7.54, D657: a saved fixed payment that was a duplicate of a listed one raises
`fixed_merged` (counted twice) under the listed payment's label, not `fixed_ended`
(rules/budget/fixed_budget.py `merged_into`, `triggers`), and the texts it is joined on
(rules/recurring/series.py `joined_payees`, D652). Invented payees and amounts."""

from decimal import Decimal
from uuid import UUID

from hausbuch.rules.budget import fixed_budget as FB
from hausbuch.rules.recurring.series import joined_payees
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import BudgetTriggerKind as K
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.plan import SavedBudget, SavedFixedPayment

EUR = Decimal
LISTED = UUID("11111111-1111-4111-8111-111111111111")  # Microsoft, as listed today
DUPLICATE = UUID("22222222-2222-4222-8222-222222222222")  # its second text, saved before D652
ENDED = UUID("33333333-3333-4333-8333-333333333333")  # a gym that really ended
CANCELLED = UUID("44444444-4444-4444-8444-444444444444")  # a duplicate the budget cancels
SECOND_SUB = UUID("55555555-5555-4555-8555-555555555555")  # one merchant's other subscription
PAYPAL = "PayPal Europe S.a.r.l. et Cie S.C.A"
CSV_TEXT = (
    PAYPAL,
    "1048648822703/PP.3016.PP/. Microsoft Payments, Ihr Einkauf bei Microsoft Payments",
)
PDF_TEXT = (
    PAYPAL,
    "PayPal Europe S.a.r.l. et Cie S.C.A 1054916531649/PP.3016.PP/. Microso ft Payments, Ihr "
    "Einkauf bei Microso ft Payments 1054916531649 5ZYJ225B9W7VW",
)


def _saved(*rows: tuple[UUID, str, str, bool]) -> SavedBudget:
    return SavedBudget(
        fixed=[
            SavedFixedPayment(
                key=k, category=C.HH_GAMING, label=label, monthly=EUR(m), cancelled=cancelled
            )
            for k, label, m, cancelled in rows
        ],
        from_month="2026-12",
    )


LISTED_FIXED = [
    FB.Fixed(LISTED, "Microsoft Payments", C.HH_GAMING, BudgetClass.WANT, EUR("14.99")),
]


def test_the_pdf_text_joins_the_csv_text_and_another_payee_does_not():
    other = (PAYPAL, "1041234567801 PP.1234.PP . DisneyPlus, Ihr Einkauf bei DisneyPlus")
    a, b, c, none = joined_payees([CSV_TEXT, PDF_TEXT, other, ("", None)])
    assert a == b and c != a and none is None


def test_merged_ended_and_cancelled():
    saved = _saved(
        (LISTED, "Microsoft Payments", "14.99", False),
        (DUPLICATE, "Microso ft Payments 1054916531649 5ZYJ225B9W7VW", "14.99", False),
        (ENDED, "McFit GmbH", "34.90", False),
        (CANCELLED, "Microsoft (alt)", "14.99", True),
    )
    # the duplicate's payment lies outside the listed series; its text is Microsoft's
    merged = FB.merged_into(saved, LISTED_FIXED, {}, {DUPLICATE: [LISTED], CANCELLED: [LISTED]})
    assert merged == {DUPLICATE: "Microsoft Payments"}
    found = FB.triggers(saved, LISTED_FIXED, EUR("5000.00"), None, merged=merged)
    assert [(t.kind, t.key, t.label, t.saved) for t in found] == [
        (K.FIXED_MERGED, DUPLICATE, "Microsoft Payments", EUR("14.99")),
        (K.FIXED_ENDED, ENDED, "McFit GmbH", EUR("34.90")),
    ]
    # without the mapping the duplicate reads ended, as before D657
    assert {t.kind for t in FB.triggers(saved, LISTED_FIXED, EUR("5000.00"), None)} == {
        K.FIXED_ENDED
    }


def test_a_saved_key_the_listed_series_holds_is_merged():
    saved = _saved(
        (LISTED, "Microsoft Payments", "14.99", False),
        (DUPLICATE, "Microso ft Payments", "12.00", False),
    )
    # its key payment is a payment of today's Microsoft series: merged at any amount
    assert FB.merged_into(saved, LISTED_FIXED, {DUPLICATE: LISTED}, {}) == {
        DUPLICATE: "Microsoft Payments"
    }


def test_a_series_whose_key_moved_was_in_the_budget_once():
    """An older statement imported moves a series' key to an older payment: the budget held
    it once (its old key only), so it reads ended and the new key new, never counted twice;
    the same when the budget cancels the listed one."""
    saved = _saved((DUPLICATE, "Microsoft Payments", "14.99", False))
    assert FB.merged_into(saved, LISTED_FIXED, {DUPLICATE: LISTED}, {DUPLICATE: [LISTED]}) == {}
    found = FB.triggers(saved, LISTED_FIXED, EUR("5000.00"), None, merged={})
    assert [(t.kind, t.key) for t in found] == [(K.FIXED_NEW, LISTED), (K.FIXED_ENDED, DUPLICATE)]
    cancelled = _saved(
        (LISTED, "Microsoft Payments", "14.99", True),
        (DUPLICATE, "Microso ft Payments", "14.99", False),
    )
    assert FB.merged_into(cancelled, LISTED_FIXED, {DUPLICATE: LISTED}, {}) == {}


def test_one_merchants_other_subscription_that_ended_stays_ended():
    """D652 keeps two subscriptions of one merchant at clearly different amounts apart; the
    one that ended has the same payee, but its amount lies outside D296's band."""
    saved = _saved(
        (LISTED, "Microsoft Payments", "14.99", False),
        (SECOND_SUB, "Microsoft Payments", "99.99", False),
    )
    assert FB.merged_into(saved, LISTED_FIXED, {}, {SECOND_SUB: [LISTED]}) == {}


def test_the_nearest_listed_amount_names_it():
    fixed = [
        *LISTED_FIXED,
        FB.Fixed(SECOND_SUB, "Microsoft 365", C.HH_GAMING, BudgetClass.WANT, EUR("13.00")),
    ]
    saved = _saved(
        (LISTED, "Microsoft Payments", "14.99", False),
        (SECOND_SUB, "Microsoft 365", "13.00", False),
        (DUPLICATE, "Microso ft Payments", "13.50", False),
    )
    got = FB.merged_into(saved, fixed, {}, {DUPLICATE: [LISTED, SECOND_SUB]})
    assert got == {DUPLICATE: "Microsoft 365"}
