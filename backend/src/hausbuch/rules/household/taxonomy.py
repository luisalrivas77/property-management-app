"""The household taxonomy (docs/phases/phase-6.md D159, D162, D165 (1), §5.3; fixture
tests/fixtures/phase6/household_categories.yaml).

One table: per household code its group (the Haushalt screen's groups, mockup 10), its
relevance (income, spending, transfer, tax) and the input a tax-relevant code proposes. The
label and the tax treatment are rules/categories.py's, the threshold rules/review.py's, so a
code has all six only when all three tables carry it; the completeness checks below and
theirs make a code without one fail at import.

Readings of the spec (named in the fixture's header too):
- D159's headings decide group and relevance: its "Income" codes are group income; its
  "Tax-relevant spending" codes are group tax and relevance tax; its "Movements" are group
  movements, with relevance transfer for the two transfer codes and spending for cash and
  the card settlement (the money leaves the household's tracked accounts to be spent).
- The depot's codes (D165 (1)) are group depot: a purchase or sale swaps cash for units
  (transfer), a distribution is income, the capital income tax is tax and the fee is
  spending.
- D159 amended 13 Nov 2026 (migration 0029, Luis): fifteen finer codes so „Sonstiges“ stops
  holding haircuts, clothes, restaurants and software; each a spending group of its own, as
  mockup 10's groups are one per code. hh_refund (money back for a purchase) is spending, so
  its credit lowers the spending total and shows as a negative group, never as income.
  hh_investment (a payment to an investment platform the app holds no account of) is a
  transfer: neither income nor spending, and the Haushalt month counts it as saved.
- D159 amended (6) 15 Nov 2026 (migration 0036, Luis: „Should we split the category into
  subcategories? Like Immobilien, Krypto, etf, etc...“): the Geldanlage group gains four
  subcategories, transfers like hh_investment, which stays as the group's fallback.
- `allowed_categories(purpose)` (D159): a private account takes the household codes, the
  transfer codes, the depot codes, bank_fees and uncategorized; the rental account takes
  every other code (phases 2-4), bank_fees and uncategorized included.
"""

from collections.abc import Mapping
from types import MappingProxyType

from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.enums import AccountPurpose
from hausbuch.schemas.household import (
    BudgetClass,
    HouseholdCode,
    HouseholdGroup,
    ProposedInput,
    Relevance,
)

G = HouseholdGroup
R = Relevance
P = ProposedInput
# Phase 10 D272: the Budget's class of a spending or tax code, Luis's answer to Q-O176
# (20 Nov 2026): §9's proposal, Friseur & Körperpflege a need, Geld an Familie a need, cash
# and a card settlement whose contents the app cannot see wants, a refund lowering wants; a
# group's „Sonstige …“ fallback follows its group.
N = BudgetClass.NEED
W = BudgetClass.WANT


def _code(
    category: C,
    group: G,
    relevance: R,
    proposes: P | None = None,
    *,
    one_off: bool = False,
    budget_class: BudgetClass | None = None,
) -> HouseholdCode:
    return HouseholdCode(
        category=category,
        group=group,
        relevance=relevance,
        proposes=proposes,
        one_off=one_off,
        budget_class=budget_class,
    )


TAXONOMY = MappingProxyType(
    {
        row.category: row
        for row in (
            # Income
            _code(C.HH_SALARY, G.INCOME, R.INCOME),
            _code(C.HH_CHILD_BENEFIT, G.INCOME, R.INCOME),
            # D159 amended (8) 15 Nov 2026 (migration 0037): a wage-replacement benefit, income
            # that proposes the year's Lohnersatzleistung (phase 4b D102, Progressionsvorbehalt)
            _code(C.HH_WAGE_REPLACEMENT, G.INCOME, R.INCOME, P.RETURN_REPLACEMENT_INCOME),
            _code(C.HH_TAX_REFUND, G.INCOME, R.INCOME),
            _code(C.HH_CAPITAL_INCOME, G.INCOME, R.INCOME),  # read by phase 8's KAP
            _code(C.HH_OTHER_INCOME, G.INCOME, R.INCOME),
            # Spending, the groups of mockup 10
            _code(C.HH_HOUSING, G.HOUSING, R.SPENDING, budget_class=N),
            _code(C.HH_GROCERIES, G.GROCERIES, R.SPENDING, budget_class=N),
            _code(C.HH_FAMILY_CHILD, G.FAMILY_CHILD, R.SPENDING, budget_class=N),
            _code(C.HH_MOBILITY, G.MOBILITY, R.SPENDING, budget_class=N),
            _code(C.HH_INSURANCE, G.INSURANCE, R.SPENDING, budget_class=N),
            # Phase 10 D658 (§7.55 1): the old catch-all of „Abos & Verträge“, retired: no longer
            # offered for a new booking, shown under „Software & Digitales“ while used
            _code(C.HH_SUBSCRIPTIONS, G.DIGITAL, R.SPENDING, budget_class=W),
            _code(C.HH_LEISURE_TRAVEL, G.LEISURE_TRAVEL, R.SPENDING, budget_class=W),
            _code(C.HH_HEALTH, G.HEALTH, R.SPENDING, budget_class=N),
            _code(C.HH_OTHER, G.OTHER, R.SPENDING, budget_class=W),
            _code(
                C.HH_INTEREST_FEES, G.OTHER, R.SPENDING, budget_class=N
            ),  # a card's interest, D176 (3)
            # D159 amended 13 Nov 2026 (migration 0029): finer spending, one group each
            _code(C.HH_PERSONAL_CARE, G.PERSONAL_CARE, R.SPENDING, budget_class=N),
            _code(C.HH_CLOTHING, G.CLOTHING, R.SPENDING, budget_class=W),
            _code(C.HH_DINING, G.DINING, R.SPENDING, budget_class=W),
            _code(C.HH_HOME, G.HOME, R.SPENDING, budget_class=W),
            _code(C.HH_ELECTRONICS, G.ELECTRONICS, R.SPENDING, one_off=True, budget_class=W),
            _code(C.HH_ONLINE_SHOPPING, G.ONLINE_SHOPPING, R.SPENDING, budget_class=W),
            _code(C.HH_FEES, G.FEES, R.SPENDING, budget_class=N),
            _code(C.HH_GIFTS, G.GIFTS, R.SPENDING, budget_class=W),
            _code(C.HH_FAMILY_TRANSFERS, G.FAMILY_TRANSFERS, R.SPENDING, budget_class=N),
            _code(C.HH_TELECOM, G.TELECOM, R.SPENDING, budget_class=N),
            _code(C.HH_WORK_EDUCATION, G.WORK_EDUCATION, R.SPENDING, one_off=True, budget_class=N),
            _code(C.HH_SPORT, G.SPORT, R.SPENDING, budget_class=W),
            _code(C.HH_TRAVEL, G.TRAVEL, R.SPENDING, budget_class=W),
            _code(
                C.HH_REFUND, G.REFUND, R.SPENDING, budget_class=W
            ),  # a negative amount among spending
            # D159 amended 14 Nov 2026 (migration 0031): fuel, inside the Mobilität group
            _code(C.HH_FUEL, G.MOBILITY, R.SPENDING, budget_class=N),
            # D159 amended 14 Nov 2026 (migration 0032): subcategories inside their parent's group
            # Phase 10 D658 (§7.55 1, 13 Dec 2026): the codes of „Abos & Verträge“ in two
            # Wünsche groups, „Medien & Unterhaltung“ and „Software & Digitales“, and the
            # memberships in Freizeit
            _code(C.HH_STREAMING, G.MEDIA, R.SPENDING, budget_class=W),
            # D159 amended (4) 14 Nov 2026 (migration 0033): cable and pay TV beside streaming
            _code(C.HH_PAY_TV, G.MEDIA, R.SPENDING, budget_class=W),
            _code(C.HH_MUSIC_AUDIO, G.MEDIA, R.SPENDING, budget_class=W),
            _code(C.HH_SOFTWARE, G.DIGITAL, R.SPENDING, budget_class=W),
            _code(C.HH_CLOUD, G.DIGITAL, R.SPENDING, budget_class=W),
            _code(C.HH_GAMING, G.MEDIA, R.SPENDING, budget_class=W),
            _code(C.HH_NEWS, G.MEDIA, R.SPENDING, budget_class=W),
            _code(C.HH_MEMBERSHIPS, G.LEISURE_TRAVEL, R.SPENDING, budget_class=W),
            _code(C.HH_PUBLIC_TRANSPORT, G.MOBILITY, R.SPENDING, budget_class=N),
            _code(C.HH_TAXI, G.MOBILITY, R.SPENDING, budget_class=W),
            _code(C.HH_PARKING, G.MOBILITY, R.SPENDING, budget_class=N),
            _code(C.HH_CAR_SERVICE, G.MOBILITY, R.SPENDING, budget_class=N),
            _code(C.HH_CAR_TAX, G.MOBILITY, R.SPENDING, budget_class=N),
            # D159 amended (7) 15 Nov 2026 (migration 0037): buying or financing a car
            # Phase 9 D236: one-off spending, out of the regular spending of a month
            _code(C.HH_CAR_PURCHASE, G.MOBILITY, R.SPENDING, one_off=True, budget_class=N),
            _code(C.HH_SUPERMARKET, G.GROCERIES, R.SPENDING, budget_class=N),
            # Phase 10 D671 (§7.60, 14 Dec 2026): Drogerie leaves Lebensmittel for a group of
            # its own, one code as 0029's groups, so no fallback; the code is unchanged
            _code(C.HH_DRUGSTORE, G.DRUGSTORE, R.SPENDING, budget_class=N),
            _code(C.HH_BAKERY, G.GROCERIES, R.SPENDING, budget_class=N),
            _code(C.HH_RESTAURANT, G.DINING, R.SPENDING, budget_class=W),
            _code(C.HH_CAFE, G.DINING, R.SPENDING, budget_class=W),
            # D159 amended (5) 15 Nov 2026 (migration 0034): bars and pubs beside the café
            _code(C.HH_BAR, G.DINING, R.SPENDING, budget_class=W),
            _code(C.HH_SWEETS, G.DINING, R.SPENDING, budget_class=W),
            _code(C.HH_FAST_FOOD, G.DINING, R.SPENDING, budget_class=W),
            _code(C.HH_DELIVERY, G.DINING, R.SPENDING, budget_class=W),
            _code(C.HH_RENT, G.HOUSING, R.SPENDING, budget_class=N),
            _code(C.HH_ENERGY, G.HOUSING, R.SPENDING, budget_class=N),
            _code(C.HH_BROADCAST_FEE, G.HOUSING, R.SPENDING, budget_class=N),
            _code(C.HH_FLAT_SEARCH, G.HOUSING, R.SPENDING, one_off=True, budget_class=N),
            _code(C.HH_INS_CAR, G.INSURANCE, R.SPENDING, budget_class=N),
            _code(C.HH_INS_LIABILITY_CONTENTS, G.INSURANCE, R.SPENDING, budget_class=N),
            _code(C.HH_INS_HEALTH, G.INSURANCE, R.SPENDING, budget_class=N),
            _code(C.HH_INS_LIFE, G.INSURANCE, R.SPENDING, budget_class=N),
            _code(C.HH_PHARMACY, G.HEALTH, R.SPENDING, budget_class=N),
            _code(C.HH_DOCTOR, G.HEALTH, R.SPENDING, budget_class=N),
            _code(C.HH_DENTAL_OPTICAL, G.HEALTH, R.SPENDING, one_off=True, budget_class=N),
            _code(C.HH_OUTINGS, G.LEISURE_TRAVEL, R.SPENDING, budget_class=W),
            _code(C.HH_BOOKS_MEDIA, G.LEISURE_TRAVEL, R.SPENDING, budget_class=W),
            _code(C.HH_HOBBIES, G.LEISURE_TRAVEL, R.SPENDING, budget_class=W),
            _code(C.HH_LODGING, G.TRAVEL, R.SPENDING, budget_class=W),
            _code(C.HH_FLIGHTS, G.TRAVEL, R.SPENDING, budget_class=W),
            # Phase 4b D397 (7 Dec 2026, migration 0065): a trip for work and its payback,
            # money that passes through: no income, no spending, no budget class
            _code(C.HH_BUSINESS_TRAVEL, G.TRAVEL, R.PASS_THROUGH, P.RETURN_BUSINESS_TRIP),
            _code(C.HH_KIDS_GEAR, G.FAMILY_CHILD, R.SPENDING, budget_class=N),
            _code(C.HH_TOYS, G.FAMILY_CHILD, R.SPENDING, budget_class=W),
            _code(C.HH_PREGNANCY_BIRTH, G.FAMILY_CHILD, R.SPENDING, one_off=True, budget_class=N),
            _code(C.HH_MOBILE_PHONE, G.TELECOM, R.SPENDING, budget_class=N),
            _code(C.HH_INTERNET, G.TELECOM, R.SPENDING, budget_class=N),
            _code(C.HH_POSTAGE, G.OTHER, R.SPENDING, budget_class=N),
            _code(C.HH_INVESTMENT, G.INVESTMENT, R.TRANSFER),  # saved, not spent
            # D159 amended (6) 15 Nov 2026 (migration 0036): the Geldanlage subcategories,
            # saved like their fallback hh_investment
            _code(C.HH_INVESTMENT_PROPERTY, G.INVESTMENT, R.TRANSFER),
            _code(C.HH_INVESTMENT_SECURITIES, G.INVESTMENT, R.TRANSFER),
            _code(C.HH_INVESTMENT_CRYPTO, G.INVESTMENT, R.TRANSFER),
            _code(C.HH_INVESTMENT_SAVINGS, G.INVESTMENT, R.TRANSFER),
            # Tax-relevant spending: each proposes the input its form already reads
            _code(C.HH_DONATION, G.TAX, R.TAX, P.RETURN_SPECIAL_EXPENSE, budget_class=W),
            _code(
                C.HH_HOUSEHOLD_SERVICES, G.TAX, R.TAX, P.RETURN_HOUSEHOLD_SERVICES, budget_class=N
            ),
            _code(C.HH_CHILDCARE, G.TAX, R.TAX, P.RETURN_CHILDCARE_COST, budget_class=N),
            _code(C.HH_PROPERTY_COST, G.TAX, R.TAX, P.TAX_PRIVATE_COST, budget_class=N),  # D161
            _code(C.HH_TAX_PAYMENT, G.TAX, R.TAX, budget_class=N),  # not modelled (phase 4b D95)
            # Movements
            _code(C.INTERNAL_TRANSFER_IN, G.MOVEMENTS, R.TRANSFER),
            _code(C.INTERNAL_TRANSFER_OUT, G.MOVEMENTS, R.TRANSFER),
            _code(C.HH_CASH, G.MOVEMENTS, R.SPENDING, budget_class=W),
            _code(C.HH_CREDIT_CARD, G.MOVEMENTS, R.SPENDING, budget_class=W),
            # The depot's own bookings (D165 (1))
            _code(C.SECURITY_PURCHASE, G.DEPOT, R.TRANSFER),
            _code(C.SECURITY_SALE, G.DEPOT, R.TRANSFER),
            _code(C.DISTRIBUTION, G.DEPOT, R.INCOME),
            _code(C.CAPITAL_INCOME_TAX, G.DEPOT, R.TAX, budget_class=N),
            _code(C.DEPOT_FEE, G.DEPOT, R.SPENDING, budget_class=N),
        )
    }
)

DEPOT_CODES = frozenset(
    {C.SECURITY_PURCHASE, C.SECURITY_SALE, C.DISTRIBUTION, C.CAPITAL_INCOME_TAX, C.DEPOT_FEE}
)
TRANSFER_CODES = frozenset({C.INTERNAL_TRANSFER_IN, C.INTERNAL_TRANSFER_OUT})
# D176 (3): a card's interest and fee lines, booked by code from the statement (they have no
# payee a rule could learn), never offered to the model, like the depot's codes.
CARD_CODES = frozenset({C.HH_INTEREST_FEES})
HOUSEHOLD_CODES = frozenset(c for c in C if c.value.startswith("hh_"))
# The codes only a private account may carry; they never reach the rental account.
PRIVATE_ONLY = HOUSEHOLD_CODES | TRANSFER_CODES | DEPOT_CODES
# The codes both purposes share (D159: bank_fees is reused for every bank kind).
SHARED = frozenset({C.BANK_FEES, C.UNCATEGORIZED})
# Tax-relevant codes: never auto-confirmed (D159). Since D160 amended (5) (15 Nov 2026) a
# person's answer for one may become a learned rule all the same (a monthly donation, a Kita
# fee: rules.matching.learnable_household); the line keeps its code.
TAX_RELEVANT = frozenset(c for c, row in TAXONOMY.items() if row.relevance is R.TAX) | {
    C.HH_BUSINESS_TRAVEL  # D397: a business trip proposes an Anlage N input
}

if set(TAXONOMY) != PRIVATE_ONLY:  # pragma: no cover - a code without its row
    raise RuntimeError("every household, transfer and depot code needs a taxonomy row")

# Phase 9 D236: the codes whose spending is one-off, left out of a month's regular spending
# (the reserve's monthly need, the free cash). Every row carries the field; a one-off code
# must be spending, since only spending is regular. Phase 10 §7.12 (D307, D308, 25 Nov 2026):
# six codes are one-off by default (the car purchase, the flat search and move, pregnancy and
# birth, electronics, work and education, dentist and glasses), each switchable by the
# household (`one_off_codes`), and one-off spending is left out of the savings rate too.
ONE_OFF = frozenset(c for c, row in TAXONOMY.items() if row.one_off)
if any(TAXONOMY[c].relevance is not R.SPENDING for c in ONE_OFF):  # pragma: no cover
    raise RuntimeError("a one-off code must count as spending")

# D307: the codes the household may switch to one-off or back: every spending code, that is
# every code the household month counts as spending (rules.health.month._role): relevance
# spending or tax outside the Geldanlage group (a tax payment, a donation, childcare, a
# craftsman's bill paid privately, the depot's capital-income tax). The defaults stay
# relevance spending (ONE_OFF above). bank_fees and uncategorized, outside this table, are
# not switchable: they have no row to carry a default (review of §7.12).
SWITCHABLE = frozenset(
    c
    for c, row in TAXONOMY.items()
    if row.relevance in (R.SPENDING, R.TAX) and row.group is not G.INVESTMENT
)


def one_off_codes(switches: Mapping[C, bool] | None = None) -> frozenset[C]:
    """D307: the codes counted as one-off: the taxonomy's default, then the household's switch
    per code (`HouseholdLevers.one_off_overrides`). A switch on a code that is not a spending
    code is ignored here (a stored row still reads) and refused when a scenario is saved."""
    if not switches:
        return ONE_OFF
    on = {c for c, v in switches.items() if v and c in SWITCHABLE}
    off = {c for c, v in switches.items() if not v}
    return frozenset((ONE_OFF - off) | on)


# Phase 10 D272: every code the household month counts as spending (relevance spending or
# tax) has a budget class, and no other code has one; the two private codes outside this
# table get theirs in rules/budget (bank_fees need, uncategorized its own line).
if any(
    (row.budget_class is not None) != (row.relevance in (R.SPENDING, R.TAX))
    for row in TAXONOMY.values()
):  # pragma: no cover - a spending code without its class
    raise RuntimeError("every spending or tax code, and only those, needs a budget class")

# „Alle bestätigen“ in Zu prüfen (D159 amended 13 Nov 2026): the plain income and spending
# codes whose waiting proposals a person may confirm as a group (POST /inbox/confirm-category).
# Never a tax-relevant code, a movement or depot code, uncategorized, nor the codes that may
# matter for a return and are confirmed one by one: capital income (phase 8's KAP), a
# tax refund (a church-tax refund lowers the Sonderausgaben), money to family (Unterhalt),
# work costs (Werbungskosten on Anlage N) and a wage-replacement benefit (the
# Progressionsvorbehalt, D159 amended (8)).
BULK_CONFIRMABLE = frozenset(
    c
    for c, row in TAXONOMY.items()
    if c in HOUSEHOLD_CODES
    and row.relevance in (R.INCOME, R.SPENDING)
    and row.group not in (G.TAX, G.MOVEMENTS, G.DEPOT)
) - {
    C.HH_CAPITAL_INCOME,
    C.HH_TAX_REFUND,
    C.HH_FAMILY_TRANSFERS,
    C.HH_WORK_EDUCATION,
    C.HH_WAGE_REPLACEMENT,
}

# D159 amended 14 Nov 2026 (migration 0032, Luis: „I want to be as detailed as possible“): a
# spending group with subcategories keeps its old code as the fallback, „Sonstige …“, for what
# fits no subcategory. Per group, that code; hh_fuel, the codes 0029 made a group of their own
# and hh_interest_fees (a card's charges, booked by code) are no fallback. D159 amended (6)
# 15 Nov 2026 (migration 0036): the Geldanlage group too, a transfer group, whose fallback
# hh_investment („Sonstige Geldanlage“) is re-sorted only into its own subcategories
# (resort_targets).
FALLBACK = MappingProxyType(
    {
        # Phase 10 D658: the two groups that took „Abos & Verträge“'s codes stand as their
        # largest code, which is no catch-all (CATCH_ALL below)
        G.MEDIA: C.HH_STREAMING,
        G.DIGITAL: C.HH_SOFTWARE,
        G.MOBILITY: C.HH_MOBILITY,
        G.GROCERIES: C.HH_GROCERIES,
        G.DINING: C.HH_DINING,
        G.HOUSING: C.HH_HOUSING,
        G.INSURANCE: C.HH_INSURANCE,
        G.HEALTH: C.HH_HEALTH,
        G.LEISURE_TRAVEL: C.HH_LEISURE_TRAVEL,
        G.TRAVEL: C.HH_TRAVEL,
        G.FAMILY_CHILD: C.HH_FAMILY_CHILD,
        G.TELECOM: C.HH_TELECOM,
        G.OTHER: C.HH_OTHER,
        G.INVESTMENT: C.HH_INVESTMENT,
    }
)
FALLBACK_CODES = frozenset(FALLBACK.values())

# Phase 10 D658 (§7.55 1, 13 Dec 2026): `hh_subscriptions` („Sonstige Abos & Verträge“), the
# fallback of the group „Abos & Verträge“ until then, is retired: no longer offered for a new
# booking (the household prompt and the picker leave it out), its stored allocations stay
# (append-only) and are re-sorted like a fallback's (services.household_resort). A lever stored
# before D658 that names it (a saved budget's line, a spending change) still stands for the
# codes it stood for then and that are still in no other group's reach (FORMER_MEMBERS): the
# media and digital codes. Not the memberships (coordinator's decision A on the review of 6b,
# 13 Dec 2026): they belong to Freizeit now, so a stored hh_subscriptions change beside a
# Freizeit change never counts them twice; a legacy budget's memberships count on Freizeit.
RETIRED = frozenset({C.HH_SUBSCRIPTIONS})
# D658: the codes that stand for a group since D658 or joined a group then; a pair of stored
# spending changes they newly put in one group still loads (refused on save only).
NEWLY_STANDING = frozenset({C.HH_STREAMING, C.HH_SOFTWARE})
NEWLY_JOINED = frozenset({C.HH_MEMBERSHIPS})
FORMER_MEMBERS = MappingProxyType(
    {
        C.HH_SUBSCRIPTIONS: frozenset(
            {
                C.HH_SUBSCRIPTIONS,
                C.HH_STREAMING,
                C.HH_PAY_TV,
                C.HH_MUSIC_AUDIO,
                C.HH_SOFTWARE,
                C.HH_CLOUD,
                C.HH_GAMING,
                C.HH_NEWS,
            }
        )
    }
)
# The catch-alls („Sonstige …“) whose lines the re-sort asks again: every fallback that is no
# group's named code (Streaming and „Software & KI“ stand for their groups without being a
# catch-all), and the retired code.
CATCH_ALL = (FALLBACK_CODES - {C.HH_STREAMING, C.HH_SOFTWARE}) | RETIRED
# The household spending codes a confirmed line in a spending fallback may be re-sorted into
# (the one-off re-sort, services.household_resort): spending outside the movement and depot
# groups (a refund too), never a card's charges, never a tax-relevant code nor a payment to an
# investment.
HOUSEHOLD_SPENDING = frozenset(
    c
    for c, row in TAXONOMY.items()
    if c in HOUSEHOLD_CODES
    and row.relevance is R.SPENDING
    and row.group not in (G.MOVEMENTS, G.DEPOT)
    and c not in CARD_CODES
    and c not in RETIRED
)

if any(TAXONOMY[c].group is not g for g, c in FALLBACK.items()):  # pragma: no cover
    raise RuntimeError("a fallback code sits in another group")


def fallback_of(category: C) -> C | None:
    """The fallback code of the group a subcategory sits in (hh_supermarket → hh_groceries,
    hh_investment_crypto → hh_investment); None for a fallback itself, for a code of a group
    without subcategories and for any code outside the groups of FALLBACK."""
    row = TAXONOMY.get(category)
    if row is None or category in FALLBACK_CODES:
        return None
    fallback = FALLBACK.get(row.group)
    if fallback is None or category in CARD_CODES:
        return None
    return fallback


def resort_targets(fallback: C) -> frozenset[C]:
    """The codes a confirmed line booked in `fallback` may be re-sorted into
    (services.household_resort): a spending catch-all (CATCH_ALL, the retired hh_subscriptions
    too, D658) any household spending code but a retired one (HOUSEHOLD_SPENDING, as 0032
    decided), hh_investment only its own subcategories (D159 amended (6)), so a payment into an
    investment is never re-sorted into spending, nor spending into an investment, without a
    person; empty for a code that is no catch-all (Streaming and „Software & KI“ included)."""
    if fallback not in CATCH_ALL:
        return frozenset()
    if TAXONOMY[fallback].relevance is R.SPENDING:
        return HOUSEHOLD_SPENDING
    return frozenset(c for c in TAXONOMY if fallback_of(c) is fallback)


_ALLOWED = MappingProxyType(
    {
        AccountPurpose.PRIVATE: PRIVATE_ONLY | SHARED,
        AccountPurpose.RENTAL: frozenset(set(C) - PRIVATE_ONLY),
    }
)


def allowed_categories(purpose: AccountPurpose) -> frozenset[C]:
    """The categories an allocation on an account of this purpose may carry (D159); the
    allocation command refuses any other with allocation.category_not_for_account (step 1)."""
    return _ALLOWED[purpose]


def household_code(category: C) -> HouseholdCode:
    """The taxonomy row of a household, transfer or depot code (KeyError for a rental one)."""
    return TAXONOMY[category]
