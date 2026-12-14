"""`hausbuch evals categorize-export` against the real database (phase 10 §7.59, D672): which
lines count as a person's category and in which tier, what is left out and why, the minimised
input, the other workspace kept out, nothing written. Invented names and amounts only."""

import json
import os
import uuid
from datetime import date
from decimal import Decimal

import pytest
from db.matching_support import World
from db.test_cli_evals_report import _owner_url
from db.test_services_private_matching import NOW, Private, _consent_both
from sqlalchemy import func, select, text

from hausbuch import cli
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.evals import categorize
from hausbuch.schemas.allocation import AllocationDraft, AllocationMethod, AllocationSet
from hausbuch.schemas.enums import ActorType
from hausbuch.services import allocations
from hausbuch.services.context import Actor

pytestmark = pytest.mark.db

TENANT = "Erika Mustermieterin"
TENANT_IBAN = "DE02120300000000202051"
PAYER_IBAN = "DE89370400440532013000"


def _member(world: World) -> World:
    """A member of the workspace (world.person), so a person's confirmation names them."""
    person = uuid.uuid4()
    world.person = Actor(ActorType.USER, f"user:{person}")  # type: ignore[attr-defined]
    with world.engine.begin() as conn:
        conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"), {"w": str(world.ws)})
        conn.execute(
            text(
                "INSERT INTO app_user (id, workspace_id, email, display_name)"
                " VALUES (:u, :w, :e, 'Mitglied') ON CONFLICT DO NOTHING"
            ),
            {"u": person, "w": world.ws, "e": f"{person.hex[:12]}@example.invalid"},
        )
    return world


@pytest.fixture
def world(app_engine, fresh_workspaces) -> World:
    return _member(World(app_engine, fresh_workspaces[0], now=NOW))


@pytest.fixture
def private(world) -> Private:
    return Private(world)


def _set(tx, method, *parts, confidence="0.900"):
    return AllocationSet(
        transaction_id=tx,
        method=method,
        confidence=Decimal("1.000") if method is AllocationMethod.USER else Decimal(confidence),
        allocations=[AllocationDraft(amount=Decimal(a), category=c) for c, a in parts],
    )


def _write(world, found, *, confirm, auto=False):
    world.cmd(allocations.record_set, found, confirm=confirm, auto=auto, actor=world.person)


def _seed(world: World, private: Private) -> dict[str, uuid.UUID]:
    world.tenancy(name=TENANT, iban=TENANT_IBAN)
    L = AllocationMethod.LLM
    U = AllocationMethod.USER
    ids = {}
    # A rental line a person booked herself (no model answer before): person, typed. Its
    # purpose names the tenant and an IBAN, which the export must not carry.
    ids["typed"] = tx = world.line(
        date(2026, 10, 7), "-412.00", name="Sanitär Beispiel GmbH",
        purpose=f"Rechnung 331 Reparatur WE 3 Mieterin {TENANT} IBAN {PAYER_IBAN}",
    )  # fmt: skip
    _write(world, _set(tx, U, ("repairs", "-412.00")), confirm=True)
    # The model said groceries, a person changed it to supermarket: person, changed_ai.
    ids["changed"] = tx = private.line(date(2026, 11, 3), "-63.27", name="Markt Beispiel")
    _write(world, _set(tx, L, ("hh_groceries", "-63.27"), confidence="0.600"), confirm=False)
    _write(world, _set(tx, U, ("hh_supermarket", "-63.27")), confirm=True)
    # The model's streaming confirmed as proposed: confirmed_ai.
    ids["confirmed"] = tx = private.line(date(2026, 11, 4), "-13.99", name="Streamingdienst")
    _write(world, _set(tx, L, ("hh_streaming", "-13.99")), confirm=False)
    world.cmd(allocations.confirm_proposed, tx, actor=world.person)
    # A person re-saved the model's café (another period): confirmed_ai, kept_ai.
    ids["kept"] = tx = private.line(date(2026, 11, 5), "-8.60", name="Café Beispiel")
    _write(world, _set(tx, L, ("hh_cafe", "-8.60")), confirm=False)
    _write(world, _set(tx, U, ("hh_cafe", "-8.60")), confirm=True)
    # Left out: auto-confirmed, still proposed, split over two codes, a retired code, a matcher.
    tx = private.line(date(2026, 11, 6), "-30.00", name="Auto Beispiel")
    world.cmd(allocations.record_set, _set(tx, L, ("hh_fuel", "-30.00")), confirm=True, auto=True)
    tx = private.line(date(2026, 11, 7), "-12.00", name="Offen Beispiel")
    _write(world, _set(tx, L, ("hh_other", "-12.00")), confirm=False)
    tx = private.line(date(2026, 11, 8), "-50.00", name="Geteilt Beispiel")
    _write(world, _set(tx, U, ("hh_home", "-30.00"), ("hh_gifts", "-20.00")), confirm=True)
    tx = private.line(date(2026, 11, 9), "-9.99", name="Alt Beispiel")
    _write(world, _set(tx, U, ("hh_subscriptions", "-9.99")), confirm=True)
    tx = private.line(date(2026, 11, 10), "-500.00", name="Eigenes Tagesgeld")
    _write(world, _set(tx, U, ("internal_transfer_out", "-500.00")), confirm=True)
    tx = world.line(date(2026, 11, 1), "1280.00", name="Mieterin", purpose="Miete 11/2026")
    _write(
        world,
        _set(tx, AllocationMethod.MATCHER_RENT, ("rent_cold", "1280.00"), confidence="1.000"),
        confirm=True,
        auto=True,
    )
    return ids


def _run(dbname, world, capsys, *extra):
    environ = {"HAUSBUCH_ADMIN_DATABASE_URL": _owner_url(dbname)}
    argv = ["evals", "categorize-export", "--workspace", str(world.ws), *extra]
    assert cli.main(argv, environ) == cli.EXIT_OK
    return capsys.readouterr()


def _allocation_rows(world):
    return world.query(
        lambda c: c.execute(select(func.count()).select_from(allocation_table)).scalar_one()
    )


def test_the_export_takes_a_persons_categories_by_tier(dbname, world, private, capsys):
    _consent_both(world)
    ids = _seed(world, private)
    before = _allocation_rows(world)

    out = _run(dbname, world, capsys)
    data = json.loads(out.out)
    cases = {c.id: c for c in categorize.load_cases(data)}  # the runner reads it as it is
    by_tx = {key: cases[str(tx)] for key, tx in ids.items()}
    assert len(cases) == 4
    assert (by_tx["typed"].tier, by_tx["typed"].origin, by_tx["typed"].account) == (
        "person",
        "typed",
        "rental",
    )
    assert by_tx["typed"].expected.value == "repairs"
    assert (by_tx["changed"].tier, by_tx["changed"].origin) == ("person", "changed_ai")
    assert by_tx["changed"].expected.value == "hh_supermarket"
    assert (by_tx["confirmed"].tier, by_tx["confirmed"].origin) == ("confirmed_ai", "confirmed_ai")
    assert (by_tx["kept"].tier, by_tx["kept"].origin) == ("confirmed_ai", "kept_ai")
    # The input is the job's minimised data: no IBAN, no tenant name; similar kept apart.
    assert TENANT not in out.out and "Mustermieterin" not in out.out
    assert PAYER_IBAN not in out.out and "[IBAN]" in by_tx["typed"].input["purpose"]
    assert by_tx["typed"].input["tenancies"] and "account_kind" in by_tx["changed"].input
    assert "similar" not in by_tx["changed"].input
    assert data["counts"]["written"] == {"person": 2, "confirmed_ai": 2}
    left = data["counts"]["left_out"]
    assert left == {
        "auto_confirmed": 1,
        "proposed": 1,
        "split_over_categories": 1,
        "code_not_asked_of_the_model": 1,
        "rule_or_matcher": 1,
        "own_account_transfer": 1,
    }
    assert "found confirmed_ai 2, person 2" in out.err and "auto_confirmed 1" in out.err
    assert "postgresql" not in out.err
    assert _allocation_rows(world) == before  # read-only


def test_private_lines_stay_out_without_the_consent(dbname, world, private, capsys):
    _seed(world, private)
    data = json.loads(_run(dbname, world, capsys).out)
    assert [c["account"] for c in data["cases"]] == ["rental"]
    assert data["counts"]["left_out"]["private_lines_not_allowed_to_the_model"] == 3


def test_another_workspace_is_not_read(dbname, app_engine, fresh_workspaces, capsys):
    a = _member(World(app_engine, fresh_workspaces[0], now=NOW))
    b = _member(World(app_engine, fresh_workspaces[1], now=NOW))
    tx = b.line(date(2026, 10, 7), "-80.00", name="Handwerker Beispiel")
    _write(b, _set(tx, AllocationMethod.USER, ("repairs", "-80.00")), confirm=True)
    data = json.loads(_run(dbname, a, capsys).out)
    assert data["cases"] == []
    assert json.loads(_run(dbname, b, capsys).out)["cases"][0]["id"] == str(tx)


def test_limit_spreads_over_categories_and_caps_a_payee(dbname, world, capsys):
    for day in range(1, 6):  # five lines of one payee, one category
        tx = world.line(date(2026, 10, day), "-10.00", name="Einerlei GmbH")
        _write(world, _set(tx, AllocationMethod.USER, ("repairs", "-10.00")), confirm=True)
    tx = world.line(date(2026, 10, 9), "-20.00", name="Stadtkasse")
    _write(world, _set(tx, AllocationMethod.USER, ("grundsteuer", "-20.00")), confirm=True)
    data = json.loads(_run(dbname, world, capsys, "--limit", "3", "--per-payee", "2").out)
    assert sorted(c["expected"] for c in data["cases"]) == ["grundsteuer", "repairs", "repairs"]
    data = json.loads(_run(dbname, world, capsys, "--per-payee", "2").out)
    assert len(data["cases"]) == 3  # the payee's other three lines never come


def test_out_writes_a_private_file_and_refuses_the_repository(dbname, world, tmp_path, capsys):
    target = tmp_path / "categorize" / "real.json"
    out = _run(dbname, world, capsys, "--out", str(target))
    assert out.out == ""
    assert json.loads(target.read_text())["format"] == categorize.FORMAT
    assert os.stat(target).st_mode & 0o777 == 0o600
    environ = {"HAUSBUCH_ADMIN_DATABASE_URL": _owner_url(dbname)}
    inside = cli.__file__  # a path inside the repository
    argv = ["evals", "categorize-export", "--workspace", str(world.ws), "--out", inside + ".json"]
    assert cli.main(argv, environ) == cli.EXIT_ERROR
    assert "inside the repository" in capsys.readouterr().err
