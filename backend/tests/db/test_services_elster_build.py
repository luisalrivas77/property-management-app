"""Phase 12 step 2: services.elster_build reads a workspace into the builder's inputs (the
drafts, the facts, the answers, the sealed identities) in one read-only pass."""

import time
import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from db.matching_support import World
from sqlalchemy import insert

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import filer_identity as identity_table
from hausbuch.elster import builder
from hausbuch.rules.tax import registry
from hausbuch.schemas.elster import HouseholdIdentity, OwnerIdentity
from hausbuch.schemas.employment import ReturnInputCreate
from hausbuch.schemas.property import OwnerCreate
from hausbuch.services.elster_build import build_inputs, current_identities, seal_identity
from hausbuch.services.owners import create_owner
from hausbuch.services.return_inputs import create_input

SETTINGS = SimpleNamespace(session_key=bytes(range(1, 33)))
OTHER = SimpleNamespace(session_key=bytes(range(2, 34)))
HID = "40404"


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return World(app_engine, fresh_workspaces[0])


def _identity(world: World, subject: str, subject_id, identity, supersedes=None):
    sealed = seal_identity(SETTINGS, world.ws, subject, subject_id, identity)
    row_id = uuid.uuid4()
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            insert(identity_table).values(
                id=row_id,
                workspace_id=world.ws,
                subject=subject,
                owner_id=subject_id if subject == "owner" else None,
                child_input_id=subject_id if subject == "child" else None,
                nonce=sealed.nonce,
                ciphertext=sealed.ciphertext,
                key_version=1,
                source="typed",
                supersedes_id=supersedes,
                recorded_at=world.now,
            )
        )
    return row_id


def _owner(world: World, name: str):
    return world.cmd(create_owner, OwnerCreate(full_name=name, church_tax=False, tax_state=None))


def _certificate(world: World, owner_id) -> ReturnInputCreate:
    with workspace_transaction(world.engine, world.ws) as conn:
        document = world._document_row(
            conn, type="lohnsteuerbescheinigung", subtype=None, title=None
        )
    return ReturnInputCreate.model_validate(
        {
            "owner_id": owner_id,
            "kind": "wage_certificate",
            "tax_year": 2026,
            "document_id": document,
            "value": {
                "period_from": "2026-01-01",
                "period_to": "2026-12-31",
                "employer": "Beispiel GmbH",
                "tax_class": 4,
                "gross": "50000.00",
                "income_tax": "8000.00",
                "pension_employee": "4650.00",
                "health_employee": "4000.00",
                "care_employee": "900.00",
                "unemployment_employee": "650.00",
            },
        }
    )


def _build(world: World, settings=SETTINGS):
    with workspace_transaction(world.engine, world.ws) as conn:
        return build_inputs(conn, settings, 2026, today=date(2027, 3, 1), hersteller_id=HID)


def test_no_tax_office_no_return(world):
    _owner(world, "Person A")
    assert _build(world) is None


def test_the_workspace_is_read_into_the_builders_inputs(world):
    a = _owner(world, "Person A")
    b = _owner(world, "Person B")
    world.cmd(create_input, _certificate(world, a.id), now=world.now)
    _identity(world, "household", None, HouseholdIdentity(tax_office="9198", city="Beispielstadt"))
    first = _identity(world, "owner", a.id, OwnerIdentity(first_name="Alt"))
    newer = _identity(
        world, "owner", a.id, OwnerIdentity(first_name="Ada", last_name="Beispiel"), first
    )

    _build(world)  # the year's rule files load once per process
    started = time.perf_counter()
    inputs = _build(world)
    built = builder.build(inputs, registry.elster_mapping(2026))
    elapsed = time.perf_counter() - started
    print(f"read and build: {elapsed * 1000:.0f} ms")
    assert elapsed < 1.0, elapsed

    assert inputs.household.state == "BY" and inputs.household.joint
    by_person = {o.person: o for o in inputs.owners}
    assert {by_person["A"].owner_id, by_person["B"].owner_id} == {a.id, b.id}
    mine = next(o for o in inputs.owners if o.owner_id == a.id)
    assert (mine.identity_id, mine.identity.first_name) == (newer, "Ada")  # the current row
    assert mine.anlage_n is not None and mine.anlage_n.gross_source == "certificate"
    other = next(o for o in inputs.owners if o.owner_id == b.id)
    assert other.anlage_n is None and other.identity_id is None  # no pay; nothing typed
    assert any(f.kind.value == "wage_certificate" for f in inputs.facts)
    # what nobody typed is a to-do naming the field, never a value
    gaps = {(i.params.get("key"), i.params.get("person")) for i in built.issues}
    assert ("vorsatz.idnr", "A") in gaps and ("vorsatz.tax_number", None) in gaps


def test_an_identity_sealed_under_another_key_does_not_open(world):
    a = _owner(world, "Person A")
    _identity(world, "owner", a.id, OwnerIdentity(first_name="Ada"))
    with workspace_transaction(world.engine, world.ws) as conn:
        assert current_identities(conn, SETTINGS)[("owner", a.id)][1].first_name == "Ada"
        assert current_identities(conn, OTHER) == {}


def test_the_letting_proposal_is_one_quick_read(world):
    from hausbuch.services.questionnaire import long_term_let, questionnaire_view

    _owner(world, "Person A")
    with workspace_transaction(world.engine, world.ws) as conn:
        questionnaire_view(conn, 2026)  # the year's files load once per process
        started = time.perf_counter()
        assert long_term_let(conn, 2026) == []
        lets = time.perf_counter() - started
        started = time.perf_counter()
        questionnaire_view(conn, 2026)
        view = time.perf_counter() - started
    print(f"long_term_let {lets * 1000:.1f} ms, questionnaire_view {view * 1000:.0f} ms")
    assert lets < 0.1
