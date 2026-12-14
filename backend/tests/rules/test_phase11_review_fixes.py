"""Phase 11 step 1, the review of 14 Dec 2026 (docs/phases/phase-11.md § As built, review
round): a decision follows its bank line across kinds (D679 (6)), a taken-over sum that grew
is a to-do with an update (D679 (7)), a refund nets into its sum, the donation ceiling is
rounded down, and a D293 dismissal names its own proposal. Pure: find, decide and the
service's pure helpers, no database. Invented names and amounts only."""

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

from hausbuch.rules.tax import registry
from hausbuch.rules.tax.booked_inputs import booked_proposals
from hausbuch.rules.tax.deductions.decide import DecideFacts, decide, line_decided
from hausbuch.rules.tax.deductions.matchers import find
from hausbuch.schemas.booked_inputs import BookedLine
from hausbuch.schemas.deductions import DeductionCandidate, FinderLine
from hausbuch.schemas.employment import OwnerReturnFacts, ReturnInputFact
from hausbuch.schemas.enums import AccountPurpose, IncomeInputKind
from hausbuch.schemas.performance import IncomeInputFact
from hausbuch.services.deductions import apply_dismissals, dismiss_key

Y = 2026
CAT = registry.deductions(Y)
A = uuid4()
WS = uuid4()
PAYPAL = "PayPal Europe S.a.r.l. et Cie S.C.A"


def _line(day, amount, category, payee, tx=None, purpose=None) -> FinderLine:
    return FinderLine(
        allocation_id=uuid4(),
        transaction_id=tx or uuid4(),
        account_purpose=AccountPurpose.PRIVATE,
        account_kind="current",
        owner_ids=[A],
        booking_date=day,
        amount=Decimal(amount),
        category=category,
        payee=payee,
        purpose=purpose,
    )


def _facts(rows=(), stored=None, gde=None) -> DecideFacts:
    pay = IncomeInputFact(
        id=uuid4(),
        owner_id=A,
        kind=IncomeInputKind.EXPECTED_GROSS_PAY,
        tax_year=Y,
        value={"amount": "60000.00"},
    )
    owner = OwnerReturnFacts(
        owner_id=A, inputs=[r for r in rows if r.owner_id == A], expected_gross_pay=pay
    )
    return DecideFacts(
        owner_facts=[owner],
        household_rows=[r for r in rows if r.owner_id is None],
        private_costs=[],
        tariff=registry.tariff(Y),
        rs=registry.anlage_n(Y),
        rule_set=registry.rule_set_or_latest(Y),
        stored=stored or {},
        gde=gde,
    )


def _stored(found, status, fact_id=None, **extra) -> DeductionCandidate:
    return DeductionCandidate(
        id=uuid4(),
        workspace_id=WS,
        candidate_key=found.key,
        tax_year=Y,
        deduction_key=found.deduction_key,
        transaction_id=found.transaction_id,
        allocation_id=found.allocation_id,
        group_key=found.group_key,
        found_by="rule",
        catalogue_version=CAT.version,
        status=status,
        return_input_id=fact_id,
        recorded_at=datetime.now(UTC),
        **extra,
    )


def _laptop_fact(fact_id=None) -> ReturnInputFact:
    return ReturnInputFact(
        id=fact_id or uuid4(),
        owner_id=A,
        kind="work_equipment",
        tax_year=Y,
        value={
            "label": "Elektronikmarkt Muster",
            "gross": "1299.00",
            "bought_on": "2026-03-12",
            "professional_share": {"numerator": 1, "denominator": 1},
            "item_class": "computer",
        },
    )


# --- A: a decision follows its line across kinds (D679 (6)) ---------------------------------


def test_a_taken_over_line_rebooked_stays_that_confirmed_card():
    tx = uuid4()
    (before,) = find(Y, CAT, [_line(date(Y, 3, 12), "-1299.00", "hh_electronics", "E", tx)])
    assert before.deduction_key == "work_equipment"
    fact = _laptop_fact()
    stored = {before.key: _stored(before, "confirmed", fact.id)}
    facts = _facts([fact], stored)
    rebooked = [_line(date(Y, 3, 12), "-1299.00", "hh_work_education", "E", tx)]
    (after,) = find(Y, CAT, rebooked, facts.decided_lines())
    assert after.deduction_key == "training" and after.key != before.key
    card = decide(after, CAT, facts)
    assert (card.state, card.key, card.deduction_key) == ("confirmed", before.key, "work_equipment")
    assert card.return_input_id == fact.id and card.proposal is None


def test_a_dismissed_line_stays_dismissed_under_another_kind():
    tx = uuid4()
    (before,) = find(Y, CAT, [_line(date(Y, 3, 12), "-1299.00", "hh_electronics", "E", tx)])
    stored = {before.key: _stored(before, "dismissed", dismiss_reason="private")}
    (after,) = find(Y, CAT, [_line(date(Y, 3, 12), "-1299.00", "hh_work_education", "E", tx)])
    card = decide(after, CAT, _facts([], stored))
    assert (card.state, card.key, card.dismiss_reason) == ("dismissed", before.key, "private")
    # Reopened (a newer `open` row of the old key): the line is open under its new kind.
    reopened = stored[before.key].model_copy(
        update={"id": uuid4(), "status": "open", "recorded_at": datetime.now(UTC)}
    )
    card = decide(after, CAT, _facts([], {before.key: reopened}))
    assert card.key == after.key and card.state in ("ready", "needs_input")


def test_a_withdrawn_fact_frees_the_line_for_its_new_kind():
    tx = uuid4()
    (before,) = find(Y, CAT, [_line(date(Y, 3, 12), "-1299.00", "hh_electronics", "E", tx)])
    fact = _laptop_fact()
    gone = _laptop_fact().model_copy(update={"withdrawn": True, "supersedes_id": fact.id})
    stored = {before.key: _stored(before, "confirmed", fact.id)}
    (after,) = find(Y, CAT, [_line(date(Y, 3, 12), "-1299.00", "hh_work_education", "E", tx)])
    card = decide(after, CAT, _facts([fact, gone], stored))
    assert card.key == after.key and card.state in ("ready", "needs_input")


def test_a_decided_line_never_joins_a_sum():
    """A line taken over as equipment, re-booked into a telecom code: its own decided card,
    not part of the year's telecom sum (that would count it twice)."""
    tx = uuid4()
    (before,) = find(Y, CAT, [_line(date(Y, 3, 12), "-1299.00", "hh_electronics", "E", tx)])
    fact = _laptop_fact()
    facts = _facts([fact], {before.key: _stored(before, "confirmed", fact.id)})
    lines = [
        _line(date(Y, 3, 12), "-1299.00", "hh_mobile_phone", "E", tx),
        _line(date(Y, 4, 3), "-39.99", "hh_mobile_phone", "Mobilfunk Muster"),
    ]
    found = {f.deduction_key: f for f in find(Y, CAT, lines, facts.decided_lines())}
    assert len(found) == 1  # both telecom: the sum and the decided line
    sums = [f for f in find(Y, CAT, lines, facts.decided_lines()) if f.group_key]
    assert [s.paid for s in sums] == [Decimal("39.99")]
    lone = [f for f in find(Y, CAT, lines, facts.decided_lines()) if f.transaction_id == tx]
    assert decide(lone[0], CAT, facts).state == "confirmed"


def test_line_decided_for_d293_follows_the_newest_row_and_the_fact():
    tx = uuid4()
    (found,) = find(Y, CAT, [_line(date(Y, 3, 12), "-1299.00", "hh_electronics", "E", tx)])
    fact = _laptop_fact()
    row = _stored(found, "confirmed", fact.id)
    assert line_decided([row], {fact.id: (None, False)}) == {tx}
    assert line_decided([row], {fact.id: (None, True)}) == frozenset()
    dismissed = _stored(found, "dismissed", dismiss_reason="private")
    assert line_decided([dismissed], {}) == {tx}


# --- F: a summed candidate stays current (D679 (7)), refunds net (§6.1) ---------------------


def _telecom(months, credit=None):
    lines = [
        _line(date(Y, m, 15), "-39.99", "hh_mobile_phone", "Mobilfunk Muster GmbH")
        for m in range(1, months + 1)
    ]
    if credit:
        lines.append(_line(date(Y, 6, 20), credit, "hh_mobile_phone", "Mobilfunk Muster GmbH"))
    (found,) = find(Y, CAT, lines)
    return found


def test_a_grown_telecom_sum_is_a_to_do_with_its_update():
    taken = _telecom(3)
    assert taken.paid == Decimal("119.97")
    fact = ReturnInputFact(id=uuid4(), owner_id=A, kind="telecom", tax_year=Y, value=taken.value)
    stored = {taken.key: _stored(taken, "confirmed", fact.id)}
    assert decide(taken, CAT, _facts([fact], stored)).state == "confirmed"
    now = _telecom(5)
    assert now.key == taken.key
    card = decide(now, CAT, _facts([fact], stored))
    assert (card.state, card.status, card.state_code) == (
        "needs_update",
        "confirmed",
        "deduction.sum_changed",
    )
    assert card.state_params == {"taken": "119.97", "now": "199.95"}
    assert card.proposal["supersedes_id"] == str(fact.id)
    assert card.proposal["from_candidate"] == str(now.key)
    assert card.proposal["value"]["bills_year"] == "199.95"


def test_a_telecom_row_corrected_to_the_new_sum_by_hand_has_no_to_do():
    taken = _telecom(3)
    fact = ReturnInputFact(id=uuid4(), owner_id=A, kind="telecom", tax_year=Y, value=taken.value)
    now = _telecom(5)
    fixed = ReturnInputFact(
        id=uuid4(),
        owner_id=A,
        kind="telecom",
        tax_year=Y,
        value=now.value,
        supersedes_id=fact.id,
    )
    stored = {taken.key: _stored(taken, "confirmed", fact.id)}
    assert decide(now, CAT, _facts([fact, fixed], stored)).state == "confirmed"


def test_a_refund_nets_into_the_telecom_sum():
    assert _telecom(3, credit="20.00").paid == Decimal("99.97")


# --- H: the donation ceiling is rounded down, as the rule rounds it -------------------------


def test_the_donation_room_is_rounded_down():
    (gift,) = find(
        Y, CAT, [_line(date(Y, 5, 2), "-200.00", "hh_memberships", "UNICEF Deutschland")]
    )
    assert gift.deduction_key == "donation"
    card = decide(gift, CAT, _facts(gde=Decimal("50000.03")))
    assert card.room_left is not None
    assert card.room_left.cap == Decimal("10000.00")  # 20 % of 50,000.03 = 10,000.006


# --- C: a D293 dismissal names its own proposal ---------------------------------------------


def test_two_donations_through_one_payment_service_are_dismissed_apart():
    lines = [
        BookedLine(
            allocation_id=uuid4(),
            booking_date=date(Y, m, 2),
            amount=Decimal(amount),
            category="hh_donation",
            payee=PAYPAL,
            purpose=purpose,
            owner_ids=[A],
        )
        for m, amount, purpose in (
            (3, "-50.00", "Ihr Einkauf bei Spendenportal Muster"),
            (5, "-80.00", "Ihr Einkauf bei Naturschutz Beispiel"),
        )
    ]
    by_id = {x.allocation_id: x for x in lines}
    proposals = [
        p.model_copy(update={"dismiss_key": dismiss_key(p, by_id)})
        for p in booked_proposals(Y, [], [], lines)
    ]
    keys = {p.dismiss_key for p in proposals}
    assert len(proposals) == 2 and len(keys) == 2 and "" not in keys
    first = next(p for p in proposals if p.difference == Decimal("50.00"))
    left = apply_dismissals(proposals, {("donation", first.dismiss_key): Decimal("50.00")})
    assert [(p.difference, p.payload["value"]["amount"]) for p in left] == [
        (Decimal("80.00"), "80.00")
    ]


def test_a_nameless_proposal_is_keyed_by_its_payments():
    line = BookedLine(
        allocation_id=uuid4(),
        booking_date=date(Y, 4, 2),
        amount=Decimal("-25.00"),
        category="hh_donation",
        owner_ids=[A],
    )
    (p,) = booked_proposals(Y, [], [], [line])
    key = dismiss_key(p, {line.allocation_id: line})
    assert key.startswith("ids:")
