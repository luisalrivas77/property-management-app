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
from hausbuch.schemas.elster import HouseholdIdentity, OwnerIdentity, SupportedPersonIdentity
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
                child_input_id=subject_id if subject in ("child", "supported_person") else None,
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


def test_no_tax_office_names_its_gaps_and_forms_no_xml(world):
    _owner(world, "Person A")
    inputs = _build(world)
    assert inputs.household.state is None
    built = builder.build(inputs, registry.elster_mapping(2026))
    assert built.values is None
    assert {"field": "household.tax_office", "form": "Vorsatz", "key": "header.tax_office"} in [
        i.params for i in built.issues
    ]


def test_an_identity_that_no_longer_fits_is_missing_not_an_error(world):
    """A sealed row whose values the schema refuses (here an IdNr of letters) counts as not
    typed: a gap, never an exception that could print the value."""
    from hausbuch.services.bank_credentials import seal
    from hausbuch.services.elster_build import identity_aad, identity_key

    a = _owner(world, "Person A")
    sealed = seal(
        identity_key(SETTINGS), '{"idnr": "abcdefghijk"}', identity_aad(world.ws, "owner", a.id)
    )
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            insert(identity_table).values(
                id=uuid.uuid4(),
                workspace_id=world.ws,
                subject="owner",
                owner_id=a.id,
                nonce=sealed.nonce,
                ciphertext=sealed.ciphertext,
                key_version=1,
                source="typed",
                recorded_at=world.now,
            )
        )
        assert current_identities(conn, SETTINGS) == {}


def test_a_child_no_longer_counting_is_not_a_fact_of_the_year(world):
    _owner(world, "Person A")
    for born in ("2001-05-01", "2026-03-10"):
        world.cmd(
            create_input,
            ReturnInputCreate.model_validate(
                {
                    "kind": "child",
                    "tax_year": 2026 if born.startswith("2026") else 2020,
                    "value": {"born_on": born},
                }
            ),
            now=world.now,
        )
    inputs = _build(world)
    born = sorted(str(f.value.born_on) for f in inputs.facts if f.kind.value == "child")
    assert born == ["2026-03-10"]  # 18 before 2026: no month in the year, as the drafts count
    assert [str(c.period_from) for c in inputs.children] == ["2026-03-01"]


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
    # D705 (6): B's pay is not known and „Kein Arbeitslohn“ was not declared: a to-do
    assert (mine.pay, other.pay) == ("certificate", "none")
    assert ("pay.gross", "B") in gaps


def test_no_pay_declared_leaves_the_anlage_n_out_without_a_todo(world):
    """D705 (6): only „Kein Arbeitslohn“ (D195) means no Anlage N and nothing to do."""
    a = _owner(world, "Person A")
    b = _owner(world, "Person B")
    world.cmd(create_input, _certificate(world, a.id), now=world.now)
    world.cmd(
        create_input,
        ReturnInputCreate.model_validate(
            {"owner_id": b.id, "kind": "no_pay", "tax_year": 2026, "value": {}}
        ),
        now=world.now,
    )
    _identity(world, "household", None, HouseholdIdentity(tax_office="9198", city="Beispielstadt"))
    inputs = _build(world)
    other = next(o for o in inputs.owners if o.owner_id == b.id)
    assert (other.pay, other.anlage_n) == ("declared_none", None)
    built = builder.build(inputs, registry.elster_mapping(2026))
    assert not [i for i in built.issues if i.params.get("key") == "pay.gross"]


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


def test_a_let_flat_is_read_with_the_letting_proposal_unconfirmed(world):
    _owner(world, "Person A")
    world.tenancy()  # open-ended since 2024: a long-term lease
    _identity(world, "household", None, HouseholdIdentity(tax_office="9198"))
    inputs = _build(world)
    assert [p.property_id for p in inputs.properties] == [world.property_id]
    flat = inputs.properties[0]
    assert flat.draft.property_id == world.property_id
    # Q-O431 as answered (D705 (16)): „an Angehörige vermietet“ is never proposed
    assert sorted((a.key, a.value, a.confirmed) for a in flat.answers) == [
        ("property.holiday_flat", "no", False),
        ("property.short_term_letting", "no", False),
    ]
    built = builder.build(inputs, registry.elster_mapping(2026))
    open_questions = {i.params["key"] for i in built.issues if i.code == "elster.questions_open"}
    assert {
        "property.holiday_flat",
        "property.short_term_letting",
        "property.let_to_relatives",
    } <= open_questions


def _person(year: int, **extra) -> ReturnInputCreate:
    return ReturnInputCreate.model_validate(
        {"kind": "supported_person", "tax_year": year, "value": {"relationship": "Mutter"}} | extra
    )


def _person_2025(world: World):
    """Last year's row, written as stored (no 2025 rule set loads in this repository)."""
    from hausbuch.db.tables import return_input as return_input_table

    row_id = uuid.uuid4()
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            insert(return_input_table).values(
                id=row_id,
                workspace_id=world.ws,
                kind="supported_person",
                tax_year=2025,
                value={"relationship": "Mutter"},
                recorded_at=world.now,
            )
        )
    return SimpleNamespace(id=row_id)


def test_a_carried_supported_person_keeps_its_identity_and_payments(world):
    """D707 (1'): the 2026 row carried from 2025 is read under the person's first row, which
    keys the identity and the payments; nothing booked, no Opfergrenze proposal."""
    a = _owner(world, "Person A")
    _identity(world, "owner", a.id, OwnerIdentity(first_name="Ada", last_name="Beispiel"))
    first = _person_2025(world)
    carried = world.cmd(create_input, _person(2026, carried_from_id=first.id), now=world.now)
    world.cmd(
        create_input,
        ReturnInputCreate.model_validate(
            {
                "kind": "maintenance_payment",
                "tax_year": 2026,
                "value": {
                    "supported_person_id": str(first.id),
                    "support_period": {"start": "2026-01-01", "end": "2026-12-31"},
                    "payment_period": {"start": "2026-01-05", "end": "2026-12-05"},
                    "amount": "3600.00",
                },
            }
        ),
        now=world.now,
    )
    identity = _identity(
        world, "supported_person", first.id, SupportedPersonIdentity(name="Beispiel, Erika")
    )
    _identity(world, "household", None, HouseholdIdentity(tax_office="9198"))
    _build(world)  # the year's rule files load once per process
    started = time.perf_counter()
    inputs = _build(world)
    built = builder.build(inputs, registry.elster_mapping(2026))
    print(
        f"read and build with a supported person: {(time.perf_counter() - started) * 1000:.0f} ms"
    )
    [person] = inputs.supported_persons
    assert (person.person_input_id, person.input_id) == (first.id, carried.id)
    assert (person.identity_id, person.identity.name) == (identity, "Beispiel, Erika")
    assert inputs.means_proposal is None
    placed = {(v.key, v.row_field) for v in built.values.values if v.instance == 1}
    assert ("supported.name", None) in placed and ("maintenance.payments", "amount") in placed
    keys = {i.params.get("key") for i in built.issues}
    assert "household.maintenance_means" in keys  # the Opfergrenze row is not typed


def test_a_payment_names_the_persons_first_row(world):
    from hausbuch.services.errors import RuleViolationError

    first = _person_2025(world)
    carried = world.cmd(create_input, _person(2026, carried_from_id=first.id), now=world.now)
    payment = {
        "kind": "maintenance_payment",
        "tax_year": 2026,
        "value": {
            "supported_person_id": str(carried.id),
            "support_period": {"start": "2026-01-01", "end": "2026-12-31"},
            "payment_period": {"start": "2026-01-05", "end": "2026-12-05"},
            "amount": "100.00",
        },
    }
    with pytest.raises(RuleViolationError, match="first row"):
        world.cmd(create_input, ReturnInputCreate.model_validate(payment), now=world.now)


def _payment(person_id, amount="100.00") -> ReturnInputCreate:
    return ReturnInputCreate.model_validate(
        {
            "kind": "maintenance_payment",
            "tax_year": 2026,
            "value": {
                "supported_person_id": str(person_id),
                "support_period": {"start": "2026-01-01", "end": "2026-12-31"},
                "payment_period": {"start": "2026-01-05", "end": "2026-12-05"},
                "amount": amount,
            },
        }
    )


def test_a_person_is_carried_into_the_year_once(world):
    """D707, review of step 2c (S1): a second carry of the same first row is refused while a
    current row of the year descends from it; after its withdrawal the carry is open again."""
    from hausbuch.services.errors import RuleViolationError

    first = _person_2025(world)
    started = time.perf_counter()
    carried = world.cmd(create_input, _person(2026, carried_from_id=first.id), now=world.now)
    print(f"carry a supported person: {(time.perf_counter() - started) * 1000:.0f} ms")
    with pytest.raises(RuleViolationError) as refused:
        world.cmd(create_input, _person(2026, carried_from_id=first.id), now=world.now)
    assert refused.value.code == "return_input.carried_from_invalid"
    corrected = world.cmd(
        create_input,
        _person(2026, supersedes_id=carried.id, carried_from_id=first.id),
        now=world.now,
    )  # a correction of the carried row is no second carry
    world.cmd(
        create_input,
        ReturnInputCreate.model_validate(
            {
                "kind": "supported_person",
                "tax_year": 2026,
                "value": {"relationship": "Mutter"},
                "supersedes_id": str(corrected.id),
                "withdrawn": True,
            }
        ),
        now=world.now,
    )
    world.cmd(create_input, _person(2026, carried_from_id=first.id), now=world.now)


def test_a_payment_needs_the_person_in_its_year(world):
    """Review of step 2c (S4): a payment naming a person without a current row in the year is
    refused; with the person confirmed for the year it is taken."""
    from hausbuch.services.errors import RuleViolationError

    first = _person_2025(world)
    with pytest.raises(RuleViolationError, match="current row in its year") as refused:
        world.cmd(create_input, _payment(first.id), now=world.now)
    assert refused.value.code == "return_input.scope_invalid"
    world.cmd(create_input, _person(2026, carried_from_id=first.id), now=world.now)
    started = time.perf_counter()
    world.cmd(create_input, _payment(first.id), now=world.now)
    print(f"write a maintenance payment: {(time.perf_counter() - started) * 1000:.0f} ms")


def test_a_person_with_payments_is_not_withdrawn(world):
    """Review of step 2c (S3), the orchestrator's decision: withdrawing a person whose year
    still has current payments naming them is refused, naming the payments; once the payments
    are withdrawn, the person is. A correction (no withdrawal) stays open."""
    from hausbuch.services.errors import RuleViolationError

    person = world.cmd(create_input, _person(2026), now=world.now)
    paid = world.cmd(create_input, _payment(person.id), now=world.now)
    fixed = world.cmd(
        create_input,
        ReturnInputCreate.model_validate(
            {
                "kind": "supported_person",
                "tax_year": 2026,
                "value": {"relationship": "Vater"},
                "supersedes_id": str(person.id),
            }
        ),
        now=world.now,
    )
    withdrawal = ReturnInputCreate.model_validate(
        {
            "kind": "supported_person",
            "tax_year": 2026,
            "value": {"relationship": "Vater"},
            "supersedes_id": str(fixed.id),
            "withdrawn": True,
        }
    )
    started = time.perf_counter()
    with pytest.raises(RuleViolationError) as refused:
        world.cmd(create_input, withdrawal, now=world.now)
    print(f"refuse a person's withdrawal: {(time.perf_counter() - started) * 1000:.0f} ms")
    assert refused.value.code == "return_input.person_has_payments"
    assert str(paid.id) in str(refused.value)
    world.cmd(
        create_input,
        _payment(person.id).model_copy(update={"supersedes_id": paid.id, "withdrawn": True}),
        now=world.now,
    )
    world.cmd(create_input, withdrawal, now=world.now)


def test_contributors_stored_without_a_year_name_no_year(world):
    """Review of step 2c (fix 6): step 2c stored the contributors' names as a list without a
    year; it opens, and names no year's contributions."""
    import json

    person = world.cmd(create_input, _person(2026), now=world.now)
    legacy = json.loads(
        SupportedPersonIdentity(name="Beispiel, Erika").model_dump_json(exclude_none=True)
    )
    legacy["contributors"] = ["Muster, Pia"]
    raw = SimpleNamespace(model_dump_json=lambda **_: json.dumps(legacy))
    _identity(world, "supported_person", person.id, raw)
    with workspace_transaction(world.engine, world.ws) as conn:
        found = current_identities(conn, SETTINGS)
    _, identity = found[("supported_person", person.id)]
    assert identity.name == "Beispiel, Erika" and identity.contributors == {}


def test_person_a_is_the_chosen_sender_else_the_certificate_holder(world):
    """Q-O433 (a): Person A is the owner who sends: the choice in Einstellungen › ELSTER, else
    the owner whose certificate is stored, else the first by name."""
    from sqlalchemy import update

    from hausbuch.db.tables import elster_certificate as certificate_table
    from hausbuch.db.tables import workspace as workspace_table

    first = _owner(world, "Person A")
    second = _owner(world, "Person B")
    assert [o.owner_id for o in _build(world).owners] == [first.id, second.id]
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(
            insert(certificate_table).values(
                workspace_id=world.ws,
                owner_id=second.id,
                nonce=bytes(12),
                ciphertext=bytes(32),
                key_version=1,
                valid_until=date(2029, 6, 30),
                holder_kind="personal_idnr",
                uploaded_at=world.now,
            )
        )
    assert [(o.person, o.owner_id) for o in _build(world).owners] == [
        ("A", second.id),
        ("B", first.id),
    ]
    with workspace_transaction(world.engine, world.ws) as conn:
        conn.execute(update(workspace_table).values(elster_sender_owner_id=first.id))
    assert [o.owner_id for o in _build(world).owners] == [first.id, second.id]
