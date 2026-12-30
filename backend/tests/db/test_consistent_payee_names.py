"""Consistent display of saved payee/subscription names across all three areas of Hausbuch:
1. Household month, fixed budget, kept items, play preview, one-offs, late bookings, differences
2. Bank accounts (list_transactions, transactions_by_id) and payment detail panel (review)
3. Tax & deductibles (deduction_overview, preview_candidate, booked_input_proposals)
Plus the empty-table fast path and read_tables cache invalidation."""

# ruff: noqa: F811 - imported pytest fixtures

from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from db.test_payee_names import CLOUD, STREAM, _series, _subscriptions
from db.test_spending_kind import (  # noqa: F401 - fixtures
    TODAY,
    _base,
    _line,
    private,
    world,
)

from hausbuch.rules.recurring.names import Names
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import (
    BudgetKeepAnswer,
    BudgetKeepCover,
    BudgetKeepKind,
    BudgetKept,
    BudgetLineChange,
    BudgetTrigger,
    BudgetTriggerKind,
    FixedBudgetView,
)
from hausbuch.schemas.deductions import PreviewBody
from hausbuch.schemas.health import HealthSnapshot, HealthSnapshotFigures, NameSource
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.household_play import PlayDraft
from hausbuch.schemas.plan import (
    BudgetKeepRequest,
    FixedBudgetSave,
    HouseholdLevers,
    HouseholdScenarioCreate,
)
from hausbuch.schemas.recurring import OneOffMarkRequest, PayeeNameSet, SpendingMarkAnswer
from hausbuch.services import (
    account_month,
    budget_keep,
    deductions,
    fixed_budget,
    health,
    household_play,
    household_scenarios,
    judgements,
    payee_names,
    read_tables,
    recurring,
    return_inputs,
    review,
    spending_marks,
    statements,
)
from hausbuch.services.plan_inputs import PlanInputs, bypass

pytestmark = pytest.mark.db


def test_fast_path_and_set_name_without_existing_rows(world, private, monkeypatch):
    _subscriptions(world, private)
    called = []
    real_recurring = payee_names.recurring_inputs

    def spy(conn, today):
        called.append(today)
        return real_recurring(conn, today)

    monkeypatch.setattr(payee_names, "recurring_inputs", spy)
    empty = world.query(lambda c: payee_names.display_payee_names(PlanInputs(c, TODAY), TODAY))
    assert isinstance(empty, Names) and not empty
    assert called == [], "empty payee_name table must skip loading recurring lines"

    # Non-display payee_names() still loads groups (even with bypass/cold cache) so set_name works.
    with bypass():
        full = world.query(lambda c: payee_names.payee_names(PlanInputs(c, TODAY), TODAY))
    assert called, "payee_names() must still load recurring lines when no payee_name rows exist"
    stream = _series(world, STREAM)
    assert full.group(stream.key) is not None
    saved = world.cmd(payee_names.set_name, PayeeNameSet(key=stream.key, name="Stream Clean"))
    assert (saved.name, saved.name_source) == ("Stream Clean", NameSource.PERSON)


def test_read_tables_declares_payee_name_and_invalidates_fixed_budget(world, private):
    assert "payee_name" in read_tables.TABLES["fixed_budget_view"]
    assert "payee_name" in read_tables.TABLES["payee_names_display"]

    _subscriptions(world, private)
    world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(name="Standard", is_default=True, levers=HouseholdLevers()),
    )
    before = world.query(fixed_budget.fixed_budget, TODAY)
    stream = _series(world, STREAM)
    stream_before = next(f for f in before.proposal.fixed if f.key == stream.sources[0])
    assert stream_before.name is None

    world.cmd(payee_names.set_name, PayeeNameSet(key=stream.key, name="Spotify"))
    after = world.query(fixed_budget.fixed_budget, TODAY)
    stream_after = next(f for f in after.proposal.fixed if f.key == stream.sources[0])
    assert (stream_after.name, stream_after.name_source) == ("Spotify", NameSource.PERSON)
    assert after.proposal.total == before.proposal.total
    assert after.proposal.saving == before.proposal.saving


def test_area1_fixed_budget_kept_play_one_offs_late_bookings_and_differences(world, private):
    _subscriptions(world, private)
    world.cmd(
        household_scenarios.create_scenario,
        HouseholdScenarioCreate(name="Standard", is_default=True, levers=HouseholdLevers()),
    )
    stream = _series(world, STREAM)
    cloud = _series(world, CLOUD)
    world.cmd(payee_names.set_name, PayeeNameSet(key=stream.key, name="Spotify"))
    world.cmd(payee_names.set_name, PayeeNameSet(key=cloud.key, name="CloudDrive"))

    # Keep stream and save budget with cloud cancelled so kept, saved.fixed and sides all appear.
    world.cmd(
        budget_keep.record_keep,
        BudgetKeepRequest(
            kind=BudgetKeepKind.FIXED, key=str(stream.sources[0]), answer=BudgetKeepAnswer.KEEP
        ),
    )
    world.cmd(
        fixed_budget.save_budget,
        FixedBudgetSave(amounts={}, cancelled=[cloud.sources[0]]),
    )
    view = world.query(fixed_budget.fixed_budget, TODAY)
    p_stream = next(f for f in view.proposal.fixed if f.key == stream.sources[0])
    assert (p_stream.name, p_stream.name_source) == ("Spotify", NameSource.PERSON)
    s_cloud = next(f for f in view.saved.fixed if f.key == cloud.sources[0])
    assert (s_cloud.name, s_cloud.name_source) == ("CloudDrive", NameSource.PERSON)
    kept_stream = next(k for k in view.kept if k.fixed_key == stream.sources[0])
    assert (kept_stream.name, kept_stream.name_source) == ("Spotify", NameSource.PERSON)
    pc_stream = next(c for c in view.sides.proposal_changes if c.fixed_key == stream.sources[0])
    assert (pc_stream.name, pc_stream.name_source) == ("Spotify", NameSource.PERSON)
    sc_cloud = next(c for c in view.sides.saved_changes if c.fixed_key == cloud.sources[0])
    assert (sc_cloud.name, sc_cloud.name_source) == ("CloudDrive", NameSource.PERSON)

    # merged_into_name resolves via payee_names helper
    merged = world.query(
        lambda c: payee_names.named_budget_changes(
            [
                BudgetLineChange(
                    key=C.HH_CLOUD,
                    fixed_key=uuid4(),
                    label="Old Cloud",
                    budget_class=BudgetClass.WANT,
                    before=Decimal("2.99"),
                    after=Decimal("0.00"),
                    difference=Decimal("-2.99"),
                    merged_into=STREAM,
                )
            ],
            recurring.recurring_found(PlanInputs(c, TODAY), TODAY).series,
            payee_names.display_payee_names(PlanInputs(c, TODAY), TODAY),
        )
    )
    assert merged[0].merged_into_name == "Spotify"

    # BudgetKeepCover.name and BudgetTrigger.name resolve cleanly in named_fixed_budget_view
    named_extras = world.query(
        lambda c: payee_names.named_fixed_budget_view(
            FixedBudgetView(
                as_of=TODAY,
                month="2027-04",
                kept=[
                    BudgetKept(
                        kind=BudgetKeepKind.CATEGORY,
                        key=C.HH_GROCERIES,
                        kept_on=TODAY,
                        covered_by=[
                            BudgetKeepCover(
                                key=C.HH_STREAMING,
                                fixed_key=stream.sources[0],
                                label=STREAM,
                                more=Decimal("12.99"),
                            )
                        ],
                    )
                ],
                triggers=[
                    BudgetTrigger(
                        kind=BudgetTriggerKind.FIXED_CHANGED,
                        key=cloud.sources[0],
                        label=CLOUD,
                        saved=Decimal("2.99"),
                        now=Decimal("4.99"),
                    ),
                    BudgetTrigger(
                        kind=BudgetTriggerKind.FIXED_MERGED,
                        key=uuid4(),
                        label=STREAM,
                        saved=Decimal("12.99"),
                    ),
                ],
            ),
            recurring.recurring_found(PlanInputs(c, TODAY), TODAY).series,
            payee_names.display_payee_names(PlanInputs(c, TODAY), TODAY),
        )
    )
    assert named_extras.kept[0].covered_by[0].name == "Spotify"
    assert [t.name for t in named_extras.triggers] == ["CloudDrive", "Spotify"]

    # PlayPreview.changes carries clean name when cancelling a fixed want
    preview = world.query(
        household_play.preview,
        TODAY,
        PlayDraft(amounts={}, cancelled=[stream.sources[0]]),
    )
    play_stream = next(c for c in preview.changes if c.fixed_key == stream.sources[0])
    assert (play_stream.name, play_stream.name_source) == ("Spotify", NameSource.PERSON)

    # MonthOneOffs carries name and name_source
    last_stream = stream.lines[-1]
    world.cmd(
        spending_marks.record_one_off,
        OneOffMarkRequest(
            allocation_id=last_stream.allocation_id, answer=SpendingMarkAnswer.ONE_OFF
        ),
        TODAY,
    )
    one_offs = world.query(judgements.month_one_offs, "2027-03", TODAY)
    hit = next(p for p in one_offs.payments if p.allocation_id == last_stream.allocation_id)
    assert (hit.name, hit.name_source) == ("Spotify", NameSource.PERSON)
    assert hit.payee == STREAM

    # _late_bookings carries name and name_source while keeping raw payee
    reads = world.query(lambda c: health.read_months(c, ["2027-03"], TODAY))
    snap = HealthSnapshot(
        id=uuid4(),
        workspace_id=world.ws,
        month_end=date(2027, 3, 31),
        net_worth_run_id=uuid4(),
        figures=HealthSnapshotFigures(
            month=reads["2027-03"].household.model_copy(update={"sources": {}}),
            window=health._window(reads, up_to="2027-03"),
        ),
        rule_version="test",
        created_at=datetime(2027, 1, 1, tzinfo=UTC),
    )
    late = world.query(health._late_bookings, reads, {"2027-03": snap}, TODAY)["2027-03"]
    late_stream = next(b for b in late if b.allocation_id == last_stream.allocation_id)
    assert (late_stream.name, late_stream.name_source) == ("Spotify", NameSource.PERSON)
    assert late_stream.payee == STREAM

    # _group_payments (used by month_differences) carries name and name_source
    gp = world.query(
        health._group_payments,
        reads["2027-03"].private.lines,
        {health.compared_group(C.HH_CLOUD, frozenset())},
        frozenset(),
        frozenset(),
        today=TODAY,
    )
    cloud_gp = next(p for p in next(iter(gp.values())) if p.payee == CLOUD)
    assert (cloud_gp.name, cloud_gp.name_source) == ("CloudDrive", NameSource.PERSON)


def test_area2_transactions_and_payment_panel_carry_payee_name(world, private):
    _subscriptions(world, private)
    stream = _series(world, STREAM)
    world.cmd(payee_names.set_name, PayeeNameSet(key=stream.key, name="Spotify"))
    tx_id = stream.lines[-1].transaction_id

    listed = world.query(statements.list_transactions, private.account_id)
    line = next(t for t in listed if t.id == tx_id)
    assert (line.payee_name, line.payee_name_source) == ("Spotify", NameSource.PERSON)
    assert line.counterparty_name == STREAM

    by_id = world.query(statements.transactions_by_id, [tx_id])
    assert (by_id[0].payee_name, by_id[0].payee_name_source) == ("Spotify", NameSource.PERSON)
    assert by_id[0].counterparty_name == STREAM

    alloc = world.query(
        lambda c: review.transaction_allocations(c, tx_id, iban_key=b"k" * 32, today=TODAY)
    )
    assert (alloc.transaction.payee_name, alloc.transaction.payee_name_source) == (
        "Spotify",
        NameSource.PERSON,
    )
    assert alloc.transaction.counterparty_name == STREAM


def test_area3_deductions_and_booked_proposals_carry_payee_name(world, private):
    _base(world, private)
    # A donation line (booked proposal) and a work-equipment line (deduction candidate)
    _, don_alloc = _line(
        world, private, date(2026, 11, 10), "-100.00", "SPENDEN VEREIN RAW", C.HH_DONATION
    )
    _, work_alloc = _line(
        world, private, date(2026, 11, 12), "-250.00", "TECH SHOP GMBH RAW", C.HH_WORK_EDUCATION
    )

    world.cmd(payee_names.set_name, PayeeNameSet(allocation_id=don_alloc, name="Spendenverein"))
    world.cmd(payee_names.set_name, PayeeNameSet(allocation_id=work_alloc, name="TechShop"))

    proposals = world.query(return_inputs.booked_input_proposals, 2026)
    don = next(p for p in proposals if p.group == "donation")
    assert don.payee_name == "Spendenverein"
    assert don.payee == "SPENDEN VEREIN RAW"
    assert don.lines[0].payee_name == "Spendenverein"
    assert don.lines[0].payee == "SPENDEN VEREIN RAW"
    # dismiss_key remains strictly derived from raw bank text
    assert don.dismiss_key is not None and "spendenverein" not in don.dismiss_key.casefold()

    overview = world.query(lambda c: deductions.deduction_overview(c, 2026, today=TODAY))
    all_cards = (
        [card for g in overview.groups for card in g.cards]
        + overview.confirmed
        + overview.dismissed
    )
    work_card = next(c for c in all_cards if any(s.allocation_id == work_alloc for s in c.sources))
    assert work_card.payee_name == "TechShop"
    assert work_card.payee == "TECH SHOP GMBH RAW"
    assert work_card.sources[0].payee_name == "TechShop"
    assert work_card.sources[0].payee == "TECH SHOP GMBH RAW"

    previewed = world.query(
        lambda c: deductions.preview_candidate(c, 2026, work_card.key, PreviewBody(), today=TODAY)
    )
    assert previewed.payee_name == "TechShop"
    assert previewed.sources[0].payee_name == "TechShop"


def test_display_free_callers_skip_payee_name_lookup(world, private, monkeypatch):
    _subscriptions(world, private)
    stream = _series(world, STREAM)
    world.cmd(payee_names.set_name, PayeeNameSet(key=stream.key, name="Spotify"))
    _line(world, private, date(2026, 11, 10), "-100.00", "SPENDEN VEREIN RAW", C.HH_DONATION)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("display_payee_names must not be called")

    monkeypatch.setattr(payee_names, "display_payee_names", forbidden)
    month_view = world.query(account_month.account_month, private.account_id, "2027-03", TODAY)
    assert month_view.lines > 0
    proposals = world.query(
        lambda c: return_inputs.booked_input_proposals(c, 2026, include_payee_names=False)
    )
    assert any(p.group == "donation" and p.payee_name is None for p in proposals)


def test_review_transaction_allocations_forwards_today(world, private, monkeypatch):
    _subscriptions(world, private)
    stream = _series(world, STREAM)
    world.cmd(payee_names.set_name, PayeeNameSet(key=stream.key, name="Spotify"))
    tx_id = stream.lines[-1].transaction_id
    future_today = date(2028, 6, 15)
    seen_today = []
    real_named = payee_names.named_transaction

    def spy(conn, line, today=None):
        seen_today.append(today)
        return real_named(conn, line, today=today)

    monkeypatch.setattr(payee_names, "named_transaction", spy)
    alloc = world.query(
        lambda c: review.transaction_allocations(c, tx_id, iban_key=b"k" * 32, today=future_today)
    )
    assert seen_today == [future_today]
    assert (alloc.transaction.payee_name, alloc.transaction.payee_name_source) == (
        "Spotify",
        NameSource.PERSON,
    )
