"""Phase 10 §7.54, D657 under hausbuch_app and RLS: a saved budget holding one payee twice
(two texts D652 now joins) shows „Budget prüfen“'s `fixed_merged` (counted twice) under the
listed payment's label, never `fixed_ended`; „Nicht jetzt“ holds it; a payment that really
ended still reads ended. The rule is tests/rules/test_phase10_budget_merged.py. The world is
test_fixed_budget's (salary, a restaurant and a market as fixed payments, a goal) with
Microsoft paid through PayPal monthly, in the CSV's text from November to January and in the
PDF statement's text from February (rows INVENTED, the texts shaped as Luis's real ones)."""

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

from hausbuch.rules.recurring import series as series_rules
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import BudgetTriggerKind as K
from hausbuch.schemas.plan import FixedBudgetDismiss, FixedBudgetSave, SavedFixedPayment
from hausbuch.services import fixed_budget as service
from hausbuch.services import household_scenarios, plan_inputs

pytestmark = pytest.mark.db

EUR = Decimal
PAYPAL = "PayPal Europe S.a.r.l. et Cie S.C.A"
CSV = "{n}/PP.3016.PP/. Microsoft Payments, Ihr Einkauf bei Microsoft Payments"
PDF = (
    "PayPal Europe S.a.r.l. et Cie S.C.A {n}/PP.3016.PP/. Microso ft Payments, Ihr Einkauf bei "
    "Microso ft Payments {n} 5ZYJ225B9W7VW"
)
CSV_DAYS = (date(2026, 11, 5), date(2026, 12, 5), date(2027, 1, 5))
PDF_DAYS = (date(2027, 2, 5), date(2027, 3, 5), date(2027, 4, 5))


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    w = World(app_engine, fresh_workspaces[0], now=NOW)
    _, private = _projected(w, groceries=True)
    w.private = private  # type: ignore[attr-defined]
    _series(w)
    _follow(w, None, goal=_goal("100000.00"))
    return w


def _pay(world: World, day: date, amount: str, purpose: str, code: C = C.HH_GAMING):
    tx = world.private.line(day, amount, name=PAYPAL, purpose=purpose)  # type: ignore[attr-defined]
    (row,) = _book(world, tx, amount, code)
    return row.id


def _microsoft(world: World) -> tuple[list, list]:
    csv = [_pay(world, d, "-14.99", CSV.format(n=104864882270 + i)) for i, d in enumerate(CSV_DAYS)]
    pdf = [_pay(world, d, "-14.99", PDF.format(n=105491653160 + i)) for i, d in enumerate(PDF_DAYS)]
    return csv, pdf


FIXED_KINDS = {K.FIXED_NEW, K.FIXED_ENDED, K.FIXED_CHANGED, K.FIXED_MERGED}


def _fixed(view) -> list:
    """The fixed payments' triggers (the world's goal needs more than the budget leaves)."""
    return [t for t in view.triggers if t.kind in FIXED_KINDS]


def _read(world: World):
    return world.query(service.fixed_budget, TODAY, None, None)


def _microsoft_keys(view) -> set:
    return {f.key for f in view.saved.fixed if "Microso" in f.label}


def test_a_payee_saved_twice_before_d652_reads_counted_twice(world, monkeypatch):
    csv, pdf = _microsoft(world)
    # the budget saved before D652: each text its own series, so two Microsoft entries
    with monkeypatch.context() as patch:
        patch.setattr(
            series_rules,
            "series_groups",
            lambda lines: [[g] for g in series_rules.payee_groups(lines)],
        )
        plan_inputs.clear()
        world.cmd(service.save_budget, FixedBudgetSave(amounts={}))
        before = _read(world)
        assert _microsoft_keys(before) == {csv[0], pdf[0]}
    plan_inputs.clear()

    got = _read(world)
    kinds = [(t.kind, t.key, t.label, t.saved, t.difference) for t in _fixed(got)]
    # one series now, keyed by the CSV's oldest payment; the PDF's entry was the duplicate
    assert kinds == [(K.FIXED_MERGED, pdf[0], "Microsoft Payments", EUR("14.99"), EUR("-14.99"))]
    assert K.FIXED_ENDED not in {t.kind for t in got.triggers}
    (row,) = [c for c in got.sides.saved_changes if c.fixed_key == pdf[0]]
    assert (row.merged_into, row.before, row.after) == ("Microsoft Payments", EUR("14.99"), 0)
    assert all(c.merged_into is None for c in got.sides.proposal_changes)
    assert got.todos  # „Budget prüfen“

    # „Nicht jetzt“ takes the fingerprint shown, so the to-do stays away
    world.cmd(service.dismiss_check, FixedBudgetDismiss(fingerprint=got.fingerprint))
    again = _read(world)
    assert again.todos == [] and [t.kind for t in _fixed(again)] == [K.FIXED_MERGED]

    # „Budget übernehmen“ saves one Microsoft entry and nothing is left to check
    world.cmd(service.save_budget, FixedBudgetSave(amounts={}))
    after = _read(world)
    assert _microsoft_keys(after) == {csv[0]} and _fixed(after) == []


def test_a_duplicate_outside_the_series_by_its_text_and_one_that_really_ended(world):
    """The text path: the saved entry's key payment is no payment of today's Microsoft series
    (a purchase outside its band), but its text is Microsoft's: counted twice. An entry whose
    payee is no listed payment's still reads ended."""
    csv, _pdf = _microsoft(world)
    purchase = _pay(world, date(2027, 3, 20), "-99.99", PDF.format(n=1055630142877))
    gym = _pay(world, date(2027, 1, 2), "-34.90", "", C.HH_SPORT)
    world.cmd(service.save_budget, FixedBudgetSave(amounts={}))

    def add_entries(ctx):
        row = household_scenarios.default_scenario(ctx.conn)
        saved = row.levers.budget
        extra = [
            SavedFixedPayment(
                key=purchase,
                category=C.HH_GAMING,
                label="Microso ft Payments 1055630142877 5ZYJ225B9W7VW",
                monthly=EUR("14.99"),
            ),
            SavedFixedPayment(key=gym, category=C.HH_SPORT, label="McFit", monthly=EUR("34.90")),
        ]
        budget = saved.model_copy(update={"fixed": [*saved.fixed, *extra]})
        return service._write(ctx, row, row.levers.model_copy(update={"budget": budget}))

    world.cmd(add_entries)
    got = _read(world)
    by_key = {t.key: (t.kind, t.label) for t in _fixed(got)}
    assert by_key == {
        purchase: (K.FIXED_MERGED, "Microsoft Payments"),
        gym: (K.FIXED_ENDED, "McFit"),
    }
    assert csv[0] in {f.key for f in got.proposal.fixed}
