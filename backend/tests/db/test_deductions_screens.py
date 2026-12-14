"""Phase 11 step 4 (docs/phases/phase-11.md §12): what the screens read besides the overview.
The preview of a card while its form is filled (the rule's figures, never the browser's), the
open count per group behind the guide's point `deduction.candidates_open` and Zu prüfen's card
per tax year, and the card's payment with its transaction and account. Invented names and
amounts only."""

from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_services_deductions import _book, _open, _overview
from db.test_services_private_matching import Private
from db.test_services_return_inputs import _certificate, _create, _document

from hausbuch.db.session import workspace_transaction
from hausbuch.schemas.api import InboxItemKind
from hausbuch.schemas.deductions import DismissBody, PreviewBody
from hausbuch.schemas.property import OwnerCreate
from hausbuch.services import deductions
from hausbuch.services.errors import ConflictError
from hausbuch.services.owners import create_owner
from hausbuch.services.review import inbox
from hausbuch.services.tax_guide import tax_guide

pytestmark = pytest.mark.db

TODAY = date(2026, 12, 14)
SHARE_60 = {"numerator": 3, "denominator": 5}
WHOLE = {"numerator": 1, "denominator": 1}


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0])


@pytest.fixture
def private(world) -> Private:
    return Private(world)


@pytest.fixture
def owner(world):
    return world.cmd(create_owner, OwnerCreate(full_name="Person A")).id


def _laptop(world, private):
    tx = private.line(date(2026, 3, 4), "-1299.00", name="Elektro Muster")
    _book(world, tx, "-1299.00", "hh_electronics")
    (card,) = _open(world)
    assert (card.deduction_key, card.state) == ("work_equipment", "needs_input")
    return tx, card


def _preview(world, card, body: PreviewBody):
    return world.query(deductions.preview_candidate, 2026, card.key, body, today=TODAY)


def test_a_card_names_its_kind_its_payment_and_its_account(world, private):
    tx, card = _laptop(world, private)
    assert (card.label_de, card.label_en) == ("Arbeitsmittel", "Work equipment")
    (source,) = card.sources
    assert source.transaction_id == tx
    assert source.account_label  # the account's label, for „Girokonto A“ on the card
    assert source.amount == Decimal("-1299.00")


def test_the_preview_gives_the_rules_figures_once_nothing_is_missing(world, private, owner):
    _create(world, **_certificate(owner, _document(world)))  # a pay source: the figures need one
    _, card = _laptop(world, private)
    assert card.amount is None and card.effect is None
    # Half filled: still asked, no figure.
    half = _preview(world, card, PreviewBody(value={"professional_share": SHARE_60}))
    assert half.state == "needs_input" and half.amount is None
    assert "item_class" in half.missing and "owner_id" in half.missing
    full = _preview(
        world,
        card,
        PreviewBody(
            value={"professional_share": SHARE_60, "item_class": "computer"}, owner_id=owner
        ),
    )
    assert full.state == "ready", full.missing
    assert full.amount is not None and full.amount > 0
    assert full.line_key == "equipment.total"
    assert full.effect is not None or full.effect_code is not None
    # A higher share counts more: the figure follows what is typed.
    whole = _preview(
        world,
        card,
        PreviewBody(
            value={"professional_share": WHOLE, "item_class": "computer"},
            owner_id=owner,
        ),
    )
    assert whole.amount is not None and whole.amount > full.amount
    # Nothing is written: the read still shows the card as it was.
    (again,) = _open(world)
    assert (again.key, again.state, again.amount) == (card.key, "needs_input", None)


def test_the_preview_of_a_decided_card_is_stale(world, private):
    _, card = _laptop(world, private)
    world.cmd(deductions.dismiss_candidate, card.key, DismissBody(reason="private"))
    with pytest.raises(ConflictError) as refused:
        _preview(world, card, PreviewBody())
    assert refused.value.constraint == deductions.CANDIDATE_STALE


def test_open_counts_per_group_as_the_overview_counts_them(world, private):
    _laptop(world, private)
    tx = private.line(date(2026, 5, 2), "-250.00", name="Lernplattform Muster")
    _book(world, tx, "-250.00", "hh_work_education")
    with workspace_transaction(world.engine, world.ws) as conn:
        counts = deductions.open_counts(conn, 2026)
        assert deductions.open_counts(conn, 2019) is None  # no catalogue: no card, no error
    assert counts == {("arbeit", None): 2}
    assert sum(counts.values()) == _overview(world).open


def test_the_guide_has_one_point_per_group_never_blocking(world, private):
    _laptop(world, private)
    with workspace_transaction(world.engine, world.ws) as conn:
        guide = tax_guide(conn, tax_year=2026, today=TODAY)
    points = [p for p in guide.points if p.code == "deduction.candidates_open"]
    assert [(p.step, p.deduction_group, p.count, p.blocking) for p in points] == [
        ("angaben", "arbeit", 1, False)
    ]
    assert points[0].topic == "work_costs"
    assert guide.deductions_open == 1
    # Not counted as open in its topic (a proposal a person may rightly leave).
    work = next(t for t in guide.topics or [] if t.topic == "work_costs")
    assert work.open == 0


def test_zu_pruefen_has_one_card_per_year_counted_once(world, private):
    with workspace_transaction(world.engine, world.ws) as conn:
        assert not [
            i for i in inbox(conn, today=TODAY) if i.kind is InboxItemKind.DEDUCTION_CANDIDATES
        ]
    _, card = _laptop(world, private)
    tx = private.line(date(2026, 5, 2), "-250.00", name="Lernplattform Muster")
    _book(world, tx, "-250.00", "hh_work_education")
    with workspace_transaction(world.engine, world.ws) as conn:
        items = [
            i for i in inbox(conn, today=TODAY) if i.kind is InboxItemKind.DEDUCTION_CANDIDATES
        ]
    (item,) = items
    assert (item.tax_year, item.count) == (2026, 2)
    assert item.reasoning == "Absetzbares 2026: 2 Vorschläge"
    assert item.question == "Möchtest du die Vorschläge jetzt durchgehen?"
    # A dismissed one is no longer counted.
    world.cmd(deductions.dismiss_candidate, card.key, DismissBody(reason="private"))
    with workspace_transaction(world.engine, world.ws) as conn:
        (item,) = [
            i for i in inbox(conn, today=TODAY) if i.kind is InboxItemKind.DEDUCTION_CANDIDATES
        ]
    assert item.reasoning == "Absetzbares 2026: 1 Vorschlag"
