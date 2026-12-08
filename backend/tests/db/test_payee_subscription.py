"""Phase 10 §7.35 (a), D455–D462 under hausbuch_app and RLS: „Abo“ on a payment (POST
/household/payee-marks `payee_subscription`), the rows and events it writes, its scope when the
payee is too broad, what the card reads (GET /household/one-off-marks), the fixed payments and
the Budget it reaches, a saved budget's „Budget prüfen“, and „Wieder automatisch erkennen“ in
its scope. The rule is tests/fixtures/phase10/payee_subscription.yaml. Invented payees and
amounts."""

import json
from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_fixed_budget import _above_target_at_once  # noqa: F401 - the file's autouse fixture
from db.test_goal_tracking import _follow, _series
from db.test_household_goal import _goal
from db.test_plan_inputs import _projected
from db.test_services_health import _book
from db.test_services_health_snapshots import NOW, TODAY
from sqlalchemy import select

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import spending_mark as mark_table
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import BudgetTriggerKind
from hausbuch.schemas.judgement import PayeeMarkRequest
from hausbuch.schemas.plan import FixedBudgetSave
from hausbuch.schemas.recurring import (
    OneOffMarkRequest,
    OneOffStep,
    RecurringInterval,
    SeriesSource,
    SpendingMarkAnswer,
)
from hausbuch.services import fixed_budget, judgements, recurring, spending_marks
from hausbuch.services.budget import household_budget
from hausbuch.services.errors import NotFoundError

pytestmark = pytest.mark.db

A = SpendingMarkAnswer
EUR = Decimal


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    """test_fixed_budget's world: salary, a restaurant and a market as fixed payments, a goal."""
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _, private = _projected(w, groceries=True)
    w.private = private  # type: ignore[attr-defined]
    _series(w)
    _follow(w, None, goal=_goal("100000.00"))
    return w


def _pay(world: World, day: date, amount: str, name: str, code: C, purpose: str = ""):
    tx = world.private.line(day, amount, name=name, purpose=purpose)  # type: ignore[attr-defined]
    (row,) = _book(world, tx, amount, code)
    return tx, row.id


def _rows(world: World) -> list[tuple]:
    m = mark_table.c
    return world.query(
        lambda c: [
            (r.allocation_id is not None, r.series_key, r.series_amount, r.answer)
            for r in c.execute(
                select(m.allocation_id, m.series_key, m.series_amount, m.answer).order_by(
                    m.created_at, m.id
                )
            )
        ]
    )


def _mark_series(world: World):
    view = world.query(recurring.recurring_payments, TODAY)
    return [s for s in view.series if s.source is SeriesSource.MARK], view


def _payee(world: World, allocation, answer: A):
    return world.cmd(
        spending_marks.record_payee,
        PayeeMarkRequest(allocation_id=allocation, answer=answer),
        TODAY,
    )


def test_abo_makes_the_payee_a_fixed_payment_and_undo_takes_it_back(world):
    tx, game = _pay(world, date(2027, 3, 30), "-12.99", "Spielwelt GmbH", C.HH_GAMING)
    (part,) = world.query(judgements.payment_one_offs, TODAY, tx)
    assert (part.payee, part.abo_amount, part.decision.abo) == ("Spielwelt GmbH", None, None)
    assert part.decision.step is OneOffStep.CATEGORY  # gaming recurs by nature
    budget_before = world.query(household_budget, TODAY)

    stored = _payee(world, game, A.PAYEE_SUBSCRIPTION)
    assert stored.answer is A.PAYEE_SUBSCRIPTION
    assert _rows(world) == [
        (True, None, None, "auto"),
        (False, "SPIELWELT GMBH", None, "payee_subscription"),
    ]
    with workspace_transaction(world.engine, world.ws) as conn:
        payloads = [
            r.payload
            for r in conn.execute(
                select(event_table.c.payload).where(event_table.c.type == "household.mark_recorded")
            )
        ]
    assert sorted(p["answer"] for p in payloads) == ["auto", "payee_subscription"]
    assert all(
        "SPIELWELT" not in json.dumps(p).upper() and "12.99" not in json.dumps(p) for p in payloads
    )

    (series,), _ = _mark_series(world)
    assert (series.key, series.interval, series.payments) == (
        "SPIELWELT GMBH",
        RecurringInterval.MONTHLY,
        1,
    )
    assert series.yearly_total == EUR("155.88")
    (part,) = world.query(judgements.payment_one_offs, TODAY, tx)
    assert part.decision.step is OneOffStep.SERIES and part.decision.abo is SeriesSource.MARK
    fixed = [f for line in world.query(household_budget, TODAY).lines for f in (line.fixed or [])]
    before = [f for line in budget_before.lines for f in (line.fixed or [])]
    assert [f.monthly for f in fixed if f not in before] == [EUR("12.99")]

    # „Wieder automatisch erkennen“: payee_auto on the key, auto on the payment
    _payee(world, game, A.PAYEE_AUTO)
    assert _mark_series(world)[0] == []
    (part,) = world.query(judgements.payment_one_offs, TODAY, tx)
    assert part.decision.abo is None and part.decision.step is OneOffStep.CATEGORY
    fixed_after = [
        f for line in world.query(household_budget, TODAY).lines for f in (line.fixed or [])
    ]
    assert fixed_after == before


def test_a_too_broad_payee_is_narrowed_to_the_amount(world):
    """D457: the payee's earlier lines were confirmed under two categories, so the „Abo“ covers
    14.99 only; „Wieder automatisch erkennen“ ends it in that scope."""
    _pay(world, date(2027, 1, 20), "-89.00", "Softwarehaus Nord", C.HH_ELECTRONICS)
    _pay(world, date(2027, 2, 5), "-14.99", "Softwarehaus Nord", C.HH_SOFTWARE)
    tx, march = _pay(world, date(2027, 3, 5), "-14.99", "Softwarehaus Nord", C.HH_SOFTWARE)
    (part,) = world.query(judgements.payment_one_offs, TODAY, tx)
    assert part.abo_amount == EUR("14.99")

    _payee(world, march, A.PAYEE_SUBSCRIPTION)
    assert _rows(world)[-1] == (False, "SOFTWAREHAUS NORD", EUR("14.99"), "payee_subscription")
    (series,), _ = _mark_series(world)
    assert (series.payments, series.last_amount) == (2, EUR("14.99"))
    reading = world.query(judgements.one_off_reading, TODAY)
    covered = {i for i, d in reading.decided.items() if d.abo is SeriesSource.MARK}
    assert len(covered) == 2  # the 89.00 purchase is not covered

    _payee(world, march, A.PAYEE_AUTO)
    assert _rows(world)[-1] == (False, "SOFTWAREHAUS NORD", EUR("14.99"), "payee_auto")
    assert _mark_series(world)[0] == []


def test_normal_on_an_abo_ends_it_and_einmalig_wins_on_one_payment(world):
    _, october = _pay(world, date(2027, 2, 28), "-12.99", "Spielwelt GmbH", C.HH_GAMING)
    tx, game = _pay(world, date(2027, 3, 30), "-12.99", "Spielwelt GmbH", C.HH_GAMING)
    _payee(world, game, A.PAYEE_SUBSCRIPTION)
    world.cmd(
        spending_marks.record_one_off,
        OneOffMarkRequest(allocation_id=october, answer=A.ONE_OFF),
        TODAY,
    )
    reading = world.query(judgements.one_off_reading, TODAY)
    assert (
        reading.decided[october].decision.one_off
        and reading.decided[october].abo is SeriesSource.MARK
    )
    assert not reading.decided[game].decision.one_off
    _payee(world, game, A.PAYEE_REGULAR)
    reading = world.query(judgements.one_off_reading, TODAY)
    assert reading.decided[game].abo is None and reading.decided[game].payee_regular
    assert _mark_series(world)[0] == []


def test_a_saved_budget_asks_again_after_abo_and_not_after_undo(world):
    """D462: the „Abo“ is a new fixed payment, so a saved budget's „Budget prüfen“ fires; after
    „Wieder automatisch erkennen“ the fixed payments match the saved ones again."""
    _, game = _pay(world, date(2027, 3, 30), "-12.99", "Spielwelt GmbH", C.HH_GAMING)
    world.cmd(fixed_budget.save_budget, FixedBudgetSave(amounts={}))
    read = lambda: world.query(fixed_budget.fixed_budget, TODAY, None, None)  # noqa: E731
    before = {t.kind for t in read().triggers}
    assert BudgetTriggerKind.FIXED_NEW not in before
    _payee(world, game, A.PAYEE_SUBSCRIPTION)
    assert BudgetTriggerKind.FIXED_NEW in {t.kind for t in read().triggers}
    _payee(world, game, A.PAYEE_AUTO)
    assert {t.kind for t in read().triggers} == before


def test_abo_on_a_payment_naming_no_payee_or_on_income_is_404(world):
    tx, income = _pay(world, date(2027, 3, 27), "500.00", "Arbeitgeber Zwei", C.HH_SALARY)
    _, nameless = _pay(world, date(2027, 3, 28), "-7.00", "", C.HH_GAMING, purpose="12345")
    for allocation in (income, nameless):
        with pytest.raises(NotFoundError):
            _payee(world, allocation, A.PAYEE_SUBSCRIPTION)
    assert [r for r in _rows(world) if r[3] == "payee_subscription"] == []


# --- The review of 8 Dec 2026 (D457–D459 amended) ---------------------------------------------


def test_probe_a_a_prime_abo_is_narrowed_and_covers_prime_only(world):
    """F1: the tapped line's own category counts for „too broad“ (its only earlier namesakes are
    online shopping), so the „Abo“ on the first Prime payment is narrowed to 8.99 and never
    covers the marketplace."""
    _pay(world, date(2027, 1, 10), "-31.50", "AMAZON PAYMENTS", C.HH_ONLINE_SHOPPING)
    _pay(world, date(2027, 2, 12), "-25.00", "AMAZON.DE MARKETPLACE", C.HH_ONLINE_SHOPPING)
    _, march = _pay(world, date(2027, 3, 15), "-8.99", "Amazon Prime", C.HH_STREAMING)
    _payee(world, march, A.PAYEE_SUBSCRIPTION)
    assert _rows(world)[-1] == (False, "AMAZON PRIME", EUR("8.99"), "payee_subscription")
    (series,), _ = _mark_series(world)
    assert (series.key, series.payments, series.last_amount) == ("AMAZON PRIME", 1, EUR("8.99"))
    assert set(series.sources) == {march}


def test_probe_b_normal_on_another_amount_keeps_a_narrowed_abo(world):
    """F3: „Normal“ on the 89.00 purchase of a too-broad payee is narrowed to 89.00, so the
    14.99 „Abo“ keeps its two payments."""
    _, purchase = _pay(world, date(2027, 1, 20), "-89.00", "Softwarehaus Nord", C.HH_ELECTRONICS)
    _, february = _pay(world, date(2027, 2, 5), "-14.99", "Softwarehaus Nord", C.HH_SOFTWARE)
    _, march = _pay(world, date(2027, 3, 5), "-14.99", "Softwarehaus Nord", C.HH_SOFTWARE)
    _payee(world, march, A.PAYEE_SUBSCRIPTION)
    _payee(world, purchase, A.PAYEE_REGULAR)
    assert _rows(world)[-1] == (False, "SOFTWAREHAUS NORD", EUR("89.00"), "payee_regular")
    (series,), _ = _mark_series(world)
    assert set(series.sources) == {february, march}
    reading = world.query(judgements.one_off_reading, TODAY)
    assert reading.decided[purchase].payee_regular and reading.decided[purchase].abo is None


def test_the_card_names_a_wide_abo_as_wide_after_a_second_category(world):
    """F4: the card reads the counting „Abo“'s stored scope as it is, not a forecast."""
    tx, game = _pay(world, date(2027, 3, 1), "-12.99", "Spielwelt GmbH", C.HH_GAMING)
    _payee(world, game, A.PAYEE_SUBSCRIPTION)
    assert _rows(world)[-1] == (False, "SPIELWELT GMBH", None, "payee_subscription")
    _pay(world, date(2027, 3, 20), "-49.00", "Spielwelt GmbH", C.HH_ELECTRONICS)
    _pay(world, date(2027, 3, 22), "-20.00", "Spielwelt GmbH", C.HH_SOFTWARE)
    (part,) = world.query(judgements.payment_one_offs, TODAY, tx)
    assert part.abo_amount is None


def test_a_payment_marked_einmalig_never_sets_the_abo_amount(world):
    """F5: the 300.00 purchase marked „Einmalig“ stays in the series, its amount is 12.99."""
    _pay(world, date(2027, 1, 30), "-12.99", "Spielwelt GmbH", C.HH_GAMING)
    _, february = _pay(world, date(2027, 2, 28), "-12.99", "Spielwelt GmbH", C.HH_GAMING)
    _, big = _pay(world, date(2027, 3, 20), "-300.00", "Spielwelt GmbH", C.HH_GAMING)
    _payee(world, february, A.PAYEE_SUBSCRIPTION)
    world.cmd(
        spending_marks.record_one_off,
        OneOffMarkRequest(allocation_id=big, answer=A.ONE_OFF),
        TODAY,
    )
    (series,), _ = _mark_series(world)
    assert (series.payments, series.last_amount, series.yearly_total) == (
        3,
        EUR("12.99"),
        EUR("155.88"),
    )
