"""Phase 10 §7.23 (a) and (c) on the database (D350, D352): every page's shared reads kept per
data version (services.plan_inputs.keep). Each read through the store equals the read with the
store bypassed, cold, warm, after the other reads and in the reverse order (a kept object one
caller changed, or a read that depends on which came first, would show here); a month read
alone equals the month taken from the span; a committed write is seen; a transaction that has
written keeps nothing; a caller's own copy may change without reaching the kept read."""

from datetime import date

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import USER, World
from db.test_plan_inputs import _counted, _projected
from db.test_services_health import _book
from db.test_services_health_snapshots import NOW, TODAY

from hausbuch.db.session import workspace_transaction
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.plan import HouseholdScenarioCreate
from hausbuch.services import (
    checklist,
    health,
    holdings,
    household_scenarios,
    judgements,
    matching,
    net_worth,
    plan,
    plan_inputs,
    portfolio_performance,
    reminders,
    review,
    tax,
    transfers,
)
from hausbuch.services.context import new_command
from hausbuch.services.prices import overview

pytestmark = pytest.mark.db

C = AllocationCategory
MONTH_END = date(2027, 3, 31)
TWELVE = [f"2026-{m:02d}" for m in range(4, 13)] + ["2027-01", "2027-02", "2027-03"]


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    plan_inputs.clear()
    yield World(app_engine, fresh_workspaces[0], now=NOW)
    plan_inputs.clear()


def _reads(world: World) -> dict:
    """Each shared read by name, as a function of a connection."""
    prop = world.property_id
    return {
        "months, one": lambda c: health.read_months(c, ["2027-02"], TODAY),
        "months, twelve": lambda c: health.read_months(c, TWELVE, TODAY),
        "months, running": lambda c: health.read_months(c, ["2027-04"], TODAY),
        "net worth": lambda c: net_worth.net_worth(c, MONTH_END),
        "net worth today": lambda c: net_worth.net_worth(c, TODAY, today=TODAY),
        "net worth overview": lambda c: net_worth.overview(c, TODAY),
        "depot cash": lambda c: net_worth.depot_cash(c, TODAY),
        "depot cash basis": lambda c: net_worth.depot_cash_basis(c, TODAY),
        "investments": lambda c: overview.assets_overview(c, TODAY, today=TODAY),
        "investments at month end": lambda c: overview.assets_overview(c, MONTH_END),
        "performance": lambda c: portfolio_performance.assets_performance(c, TODAY),
        "crypto": lambda c: holdings.crypto_holdings(c, TODAY, today=TODAY),
        "open transfers": lambda c: transfers.open_transfers(c, TODAY),
        "idle cards": lambda c: reminders.idle_cards(c),
        "one-off reading": lambda c: judgements.one_off_reading(c, TODAY),
        "draft facts": lambda c: tax.draft_facts(c, prop, tax_year=2026, today=TODAY),
        "draft facts, proofs": lambda c: tax.draft_facts(
            c, prop, tax_year=2026, today=TODAY, private_proofs=True
        ),
        "checklist facts": lambda c: checklist.checklist_facts(c, prop),
    }


def _read(world: World, read):
    with workspace_transaction(world.engine, world.ws) as conn:
        return read(conn)


def _uncached(world: World, read):
    with plan_inputs.bypass():
        return _read(world, read)


def test_every_shared_read_equals_the_uncached_read_cold_warm_and_in_reverse(world):
    _projected(world)
    reads = _reads(world)
    plan_inputs.clear()
    expected = {name: _uncached(world, read) for name, read in reads.items()}
    assert len(plan_inputs.STORE) == 0  # bypassed: nothing kept

    for order in (list(reads), list(reversed(reads))):
        plan_inputs.clear()
        with _counted(world) as cold:
            for name in order:
                assert _read(world, reads[name]) == expected[name], name
        with _counted(world) as warm:
            for name in order:
                assert _read(world, reads[name]) == expected[name], name
        assert warm[0] < cold[0] / 3, (warm[0], cold[0])


def test_a_month_read_alone_equals_the_month_taken_from_the_span(world):
    _projected(world)
    plan_inputs.clear()
    span = _read(world, lambda c: health.read_months(c, TWELVE, TODAY))
    for month in ("2026-04", "2026-11", "2027-03"):
        alone = _uncached(world, lambda c, m=month: health.read_months(c, [m], TODAY))
        assert _read(world, lambda c, m=month: health.read_months(c, [m], TODAY)) == alone
        assert alone[month] == span[month]


def test_a_committed_write_is_seen_by_every_shared_read(world):
    _, private = _projected(world)
    reads = _reads(world)
    before = {name: _read(world, read) for name, read in reads.items()}
    line = private.line(date(2027, 2, 22), "-450.00", name="Trattoria Muster")
    _book(world, line, "-450.00", C.HH_RESTAURANT)
    after = {name: _read(world, read) for name, read in reads.items()}
    for name, read in reads.items():
        assert after[name] == _uncached(world, read), name
    assert after["months, one"] != before["months, one"]
    assert after["net worth today"] != before["net worth today"]


def test_a_transaction_that_has_written_keeps_no_shared_read(world):
    """Inside a transaction that wrote (a new default scenario), the shared reads read the
    database and keep nothing; rolled back, the next read equals the uncached one."""
    _projected(world)
    plan_inputs.clear()
    with pytest.raises(_Rollback), workspace_transaction(world.engine, world.ws) as conn:
        ctx = new_command(conn, world.ws, USER, now=NOW)
        household_scenarios.create_scenario(
            ctx,
            HouseholdScenarioCreate(
                name="Entwurf",
                is_default=True,
                supersedes_id=plan.default_scenario(conn).id,
                levers=plan.default_scenario(conn).levers,
            ),
        )
        for read in _reads(world).values():
            read(conn)
        raise _Rollback
    assert len(plan_inputs.STORE) == 0
    for name, read in _reads(world).items():
        assert _read(world, read) == _uncached(world, read), name


class _Rollback(Exception):
    pass


def test_a_callers_copy_may_change_without_reaching_the_kept_read(world):
    _projected(world)
    plan_inputs.clear()
    with workspace_transaction(world.engine, world.ws) as conn:
        cards = reminders.idle_cards(conn)
        cards.add(world.property_id)
        legs = transfers.open_transfers(conn, TODAY)
        legs.append(None)
        facts, documents = checklist.checklist_facts(conn, world.property_id)
        documents.clear()
        figure = net_worth.net_worth(conn, TODAY, today=TODAY)
    with workspace_transaction(world.engine, world.ws) as conn:
        assert world.property_id not in reminders.idle_cards(conn)
        assert None not in transfers.open_transfers(conn, TODAY)
        assert (
            checklist.checklist_facts(conn, world.property_id)[1]
            == _uncached(world, lambda c: checklist.checklist_facts(c, world.property_id))[1]
        )
        assert net_worth.net_worth(conn, TODAY, today=TODAY) == figure
    del facts


def test_a_transactions_answers_equal_the_uncached_ones_and_share_the_line_free_reads(world):
    """§7.23 (c): two lines of the same payee and one of another; each line's answer through
    the kept reads equals the uncached one, and a second line reads fewer statements."""
    _, private = _projected(world)
    lines = [
        private.line(date(2027, 3, 28), "-41.00", name="Trattoria Muster"),
        private.line(date(2027, 3, 29), "-42.00", name="Trattoria Muster"),
        private.line(date(2027, 3, 30), "-43.00", name="Markt Muster"),
    ]

    def answer(tx):
        return lambda c: review.transaction_allocations(c, tx, iban_key=TEST_IBAN_KEY, today=TODAY)

    expected = [_uncached(world, answer(tx)) for tx in lines]
    plan_inputs.clear()
    with _counted(world) as first:
        assert _read(world, answer(lines[0])) == expected[0]
    with _counted(world) as second:
        assert _read(world, answer(lines[1])) == expected[1]
    assert second[0] < first[0]
    assert _read(world, answer(lines[2])) == expected[2]
    for tx, want in zip(reversed(lines), reversed(expected), strict=True):
        assert _read(world, answer(tx)) == want
    # the name rule's history leaves the line itself out, kept or not
    with workspace_transaction(world.engine, world.ws) as conn:
        tx = matching.load_line(conn, lines[0]).tx
        assert all(h.transaction_id != lines[0] for h in matching.name_lines(conn, tx))
