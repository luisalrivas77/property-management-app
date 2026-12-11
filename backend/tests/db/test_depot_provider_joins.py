"""Phase 10 §7.49 (D647, 11 Dec 2026): a depot given a provider on Konten takes the extra
(clearing) IBANs the provider's other depots hold, as the payout tick's fan-out (D645) would
have given it: one row and one account.iban_added each, the waiting lines naming the IBAN
matched again. The case: one portfolio of a provider was created without one, so a payout's
tick taught its clearing IBAN to the other two only. Invented IBANs and names only."""

from datetime import date
from uuid import UUID

import pytest
from db.db_support import TEST_IBAN_KEY
from db.matching_support import World
from db.test_depot_shared_iban import CLEARING, _depot, _extras, _payout_ticked
from db.test_paid_out_from_depot import NOW, _household, _offer
from db.test_paid_out_from_depot import _extras as _holders
from db.test_services_private_matching import NOW as WORLD_NOW
from db.test_services_private_matching import Private
from db.test_transfer_iban_tick import _events
from sqlalchemy import select, text

from hausbuch.db.tables import account_extra_iban
from hausbuch.db.tables import matching_rule as rule_table
from hausbuch.jobs import enqueue
from hausbuch.schemas.api import PaidOutFromDepotBody
from hausbuch.schemas.household import TransferIbanOutcome
from hausbuch.services import accounts, matching
from hausbuch.services.iban import protect_iban

pytestmark = pytest.mark.db

T = TransferIbanOutcome
MASKED = protect_iban(CLEARING, TEST_IBAN_KEY).masked


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0], now=WORLD_NOW)


@pytest.fixture
def bank(world) -> Private:
    return Private(world)


@pytest.fixture
def depots(world) -> list[Private]:
    """Two portfolios of one provider, one portfolio without a provider, a depot of another
    provider."""
    return [
        _depot(world, "Portfolio Nord", 601, "Quirion"),
        _depot(world, "Portfolio Süd", 602, " quirion"),
        _depot(world, "Portfolio West", 603, None),
        _depot(world, "Anderes Depot", 604, "Andere Bank"),
    ]


def _set_provider(world: World, depot: Private, provider: str | None):
    return world.cmd(accounts.update_account, depot.account_id, provider=provider)


def _added(world: World, depot: Private):
    return [e for e in _events(world, "account.iban_added") if e.entity_id == depot.account_id]


def test_a_depot_given_the_provider_takes_its_portfolios_iban(world, bank, depots):
    nord, sued, west, other = depots
    _link, _cash_out, credit = _payout_ticked(world, bank, nord)
    assert _extras(world, nord) == _extras(world, sued) == [MASKED]
    assert _extras(world, west) == []  # no provider: the tick's fan-out missed it

    updated = _set_provider(world, west, "quirion ")

    assert updated.provider == "quirion "  # stored as typed
    assert _extras(world, west) == [MASKED]
    [added] = _added(world, west)
    assert added.payload["iban_masked"] == MASKED
    assert added.payload["transaction_id"] == str(credit)  # the line that taught it
    assert added.payload["rules_switched_off"] == []
    assert _extras(world, other) == []
    later = bank.line(date(2026, 11, 2), "200.00", name="quirion", iban=CLEARING)
    assert world.query(accounts.transfer_iban_outcome, west.account_id, later) is T.KNOWN

    # the same PATCH again, or the provider re-spelled: nothing more
    _set_provider(world, west, "quirion ")
    _set_provider(world, west, "QUIRION")
    assert len(_added(world, west)) == 1
    # away and back: the depot holds it already (its rows stay; „Vergessen“ removes them)
    _set_provider(world, west, "Andere Bank")
    assert _extras(world, west) == [MASKED]
    _set_provider(world, west, "Quirion")
    assert len(_added(world, west)) == 1
    assert _extras(world, west) == [MASKED]


def test_a_forgotten_iban_is_not_taken_back_by_a_respelling(world, bank, depots):
    nord, _sued, west, _other = depots
    _payout_ticked(world, bank, nord)
    _set_provider(world, west, "Quirion")
    [extra] = _account(world, west.account_id).extra_ibans
    world.cmd(accounts.forget_extra_iban, west.account_id, extra.id)
    assert _extras(world, west) == []
    _set_provider(world, west, "quirion")  # the same provider, re-spelled
    assert _extras(world, west) == []
    assert len(_added(world, west)) == 1


def test_a_depot_of_another_provider_takes_nothing(world, bank, depots):
    nord, _sued, _west, other = depots
    _payout_ticked(world, bank, nord)
    _set_provider(world, other, "Dritte Bank")
    assert _extras(world, other) == []
    assert _added(world, other) == []
    # a provider no other depot has: nothing either
    _set_provider(world, other, "quirion fremd")
    assert _extras(world, other) == []


def test_the_waiting_lines_naming_the_iban_are_matched_again(world, bank, depots):
    """A line on the household's bank account naming the clearing IBAN, waiting in Zu prüfen:
    once the depot holds the IBAN its account trigger picks the line, as after a tick."""
    nord, _sued, west, _other = depots
    _payout_ticked(world, bank, nord)
    waiting = bank.line(date(2026, 11, 3), "-120.00", name="quirion", iban=CLEARING)
    world.query(lambda c: c.execute(text("DELETE FROM procrastinate_jobs")))
    assert world.query(matching.waiting_lines, enqueue.TRIGGER_ACCOUNT, west.account_id) == []

    _set_provider(world, west, "Quirion")

    found = world.query(matching.waiting_lines, enqueue.TRIGGER_ACCOUNT, west.account_id)
    assert found == [waiting]
    queued = world.query(
        lambda c: list(
            c.execute(
                text(
                    "SELECT args->>'trigger' FROM procrastinate_jobs"
                    " WHERE task_name = 'rematch_waiting' AND status = 'todo'"
                )
            ).scalars()
        )
    )
    assert enqueue.waiting_trigger(enqueue.TRIGGER_ACCOUNT, west.account_id) in queued


def test_a_depot_without_provider_group_writes_nothing(world, bank, depots):
    """The provider of a depot whose provider has no other depot holding an IBAN: one PATCH,
    no extra IBAN, no iban_added (the common case on Konten)."""
    _nord, _sued, west, _other = depots
    _set_provider(world, west, "Quirion")
    assert _extras(world, west) == []
    assert _events(world, "account.iban_added") == []


# --- With the payout button „Aus eigenem Depot ausgezahlt“ (§7.48) ------------------------


def _patch(run, ws, account_id: UUID, provider: str | None):
    return run(ws, accounts.update_account, account_id, provider=provider, now=NOW)


def test_the_payout_offer_groups_the_depot_under_its_provider(run, read, fresh_workspaces):
    ws, _ = fresh_workspaces
    _current, depots, credit = _household(
        run, ws, [("Nord", "Quirion"), ("West", None), ("Süd", "quirion")]
    )
    nord, west, sued = depots
    offer = _offer(read, ws, credit)
    assert [(g.provider, [d.label for d in g.depots]) for g in offer.providers] == [
        ("Quirion", ["Nord", "Süd"]),
        (None, ["West"]),
    ]

    _patch(run, ws, west, "quirion ")

    offer = _offer(read, ws, credit)
    assert [(g.provider, [d.label for d in g.depots]) for g in offer.providers] == [
        ("Quirion", ["Nord", "Süd", "West"])
    ]
    assert _holders(read, ws) == []  # nobody held an IBAN yet: nothing to take
    run(
        ws,
        accounts.paid_out_from_depot,
        credit,
        PaidOutFromDepotBody(account_id=nord),
        iban_key=TEST_IBAN_KEY,
        now=NOW,
    )
    assert _holders(read, ws) == sorted([nord, west, sued])  # the fan-out reaches it now


def test_joined_late_and_forgotten_last_switches_the_rules_back_on(run, read, fresh_workspaces):
    """The payout learned with the portfolio outside the group (its rule on the clearing IBAN
    switched off, recorded on the two depots' events); the portfolio joins later with an event
    naming no rule. Forgetting the IBAN on every depot, the joined one last, still switches the
    rule back on: the forget reads every holder's events."""
    ws, _ = fresh_workspaces
    _current, depots, credit = _household(
        run, ws, [("Nord", "Quirion"), ("West", None), ("Süd", "quirion")]
    )
    nord, west, sued = depots
    run(
        ws,
        accounts.paid_out_from_depot,
        credit,
        PaidOutFromDepotBody(account_id=nord),
        iban_key=TEST_IBAN_KEY,
        now=NOW,
    )
    assert _holders(read, ws) == sorted([nord, sued])
    enabled = lambda: read(ws, lambda c: c.execute(select(rule_table.c.enabled)).scalars().all())  # noqa: E731
    assert enabled() == [False]

    _patch(run, ws, west, "Quirion")
    assert _holders(read, ws) == sorted([nord, west, sued])

    x = account_extra_iban.c
    for depot in (nord, sued, west):
        extra = read(
            ws,
            lambda c, d=depot: c.execute(
                select(x.id).where(x.account_id == d, x.removed_at.is_(None))
            ).scalar_one(),
        )
        assert enabled() == [False]
        run(ws, accounts.forget_extra_iban, depot, extra, now=NOW)
    assert enabled() == [True]


def _account(world: World, account_id):
    listed = world.query(lambda c: accounts.with_learned_iban(c, accounts.list_accounts(c)))
    return next(x for x in listed if x.id == account_id)
