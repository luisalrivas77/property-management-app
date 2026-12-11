"""GET /api/properties/{id}/anlage-v (docs/phases/phase-3.md §10): the draft over HTTP, its
years and its error codes. Most tests replace draft() by a stub returning a minimal draft (the
rule's own fixtures test what it computes); one runs the real rule end to end over a
reconciled statement and two confirmed answers."""

from datetime import date
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from api_support import TOKEN_A, TOKEN_B, auth_for, create, flat, ok
from db.db_support import _admin
from db.matching_support import World
from db.test_services_private_matching import NOW as PRIVATE_NOW
from db.test_services_private_matching import Private
from test_bank_parsers import CAMT, build

from hausbuch.db.session import workspace_transaction
from hausbuch.schemas.allocation import (
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
)
from hausbuch.schemas.tax import (
    AnlageVDraft,
    Coverage,
    DraftHeader,
    DraftTotals,
    RuleSetStamp,
    TaxInputCreate,
)
from hausbuch.services import allocations
from hausbuch.services import tax as tax_service
from hausbuch.services.tax_inputs import create_tax_input

pytestmark = pytest.mark.db


def _minimal(facts, tax_year, rule_set) -> AnlageVDraft:
    return AnlageVDraft(
        property_id=facts.property.id,
        tax_year=tax_year,
        rule_set=RuleSetStamp(
            tax_year=rule_set.tax_year,
            version=rule_set.version,
            form_year=rule_set.form.form_year,
            form_status=rule_set.form.status,
        ),
        header=DraftHeader(
            transfer_date=facts.property.purchase_date, completed=facts.property.build_year
        ),
        totals=DraftTotals(
            income=Decimal("0.00"),
            costs=Decimal("0.00"),
            result=Decimal("0.00"),
            income_rounded=0,
            costs_rounded=0,
            result_rounded=0,
        ),
        coverage=Coverage(months_owned=12, months_covered=0),
    )


@pytest.fixture
def stub_draft(monkeypatch) -> list:
    calls: list = []

    def fake(facts, tax_year, rule_set):
        calls.append((facts, tax_year, rule_set))
        return _minimal(facts, tax_year, rule_set)

    monkeypatch.setattr(tax_service, "draft", fake)
    return calls


def _draft(client, property_id, **params):
    return client.get(f"/api/properties/{property_id}/anlage-v", params=params)


def test_the_draft_of_a_year(client_a, stub_draft):
    setup = flat(client_a)  # bought 1 May 2024
    pid = setup["property"]["id"]
    body = ok(_draft(client_a, pid, tax_year=2026))
    assert body["property_id"] == pid
    assert body["tax_year"] == 2026
    assert body["rule_set"]["form_status"] == "provisional"
    assert body["header"]["transfer_date"] == "2024-05-01"
    assert body["totals"]["result"] == "0.00"  # money stays a decimal string
    ((facts, year, rule_set),) = stub_draft
    assert facts.property.id == UUID(pid)
    assert (year, rule_set.tax_year) == (2026, 2026)
    assert [t.id for t in facts.tenancies] == [UUID(setup["tenancy"]["id"])]


def test_a_year_outside_the_available_years_is_422(client_a, stub_draft):
    pid = flat(client_a)["property"]["id"]
    response = _draft(client_a, pid, tax_year=2023)
    assert response.status_code == 422
    assert response.json()["code"] == "tax.year_not_available"
    assert stub_draft == []


def test_a_year_without_a_rule_set_is_422(client_a, stub_draft):
    pid = flat(client_a)["property"]["id"]
    response = _draft(client_a, pid, tax_year=2024)
    assert response.status_code == 422
    assert response.json()["code"] == "tax.no_rule_set"
    assert stub_draft == []


def test_the_year_is_required_and_bounded(client_a, stub_draft):
    pid = flat(client_a)["property"]["id"]
    assert _draft(client_a, pid).status_code == 422
    response = _draft(client_a, pid, tax_year=1999)
    assert response.status_code == 422
    assert response.json()["error"] == "validation"


def test_an_unknown_or_foreign_property_is_404(client_a, client_b, stub_draft):
    pid = flat(client_a)["property"]["id"]
    for client, property_id in ((client_a, str(uuid4())), (client_b, pid)):
        response = _draft(client, property_id, tax_year=2026)
        assert response.status_code == 404
        assert response.json()["error"] == "not_found"
    assert stub_draft == []


def test_today_bounds_the_years(client_a, stub_draft):
    """The current (Berlin) year is the last available one."""
    pid = flat(client_a)["property"]["id"]
    next_year = date.today().year + 1
    response = _draft(client_a, pid, tax_year=next_year)
    assert response.status_code == 422
    assert response.json()["code"] == "tax.year_not_available"


# --- End to end: the real rule over a statement and two answers ---------------------------

SAMPLE_IBAN = "DE50100000000000000001"
ZIP = build(next(c for c in CAMT.cases if c.id == "sparkasse_zip_of_daily_reports").input)


@pytest.fixture
def sessions(fresh_workspaces, dbname):
    """Sessions whose users exist, so a confirmation's confirmed_by (FK to app_user) is real."""
    a, b = fresh_workspaces
    auths = {TOKEN_A: auth_for(a), TOKEN_B: auth_for(b)}
    with _admin(dbname) as conn:
        for auth in auths.values():
            conn.execute(
                "INSERT INTO app_user (id, workspace_id, email, display_name)"
                " VALUES (%s, %s, %s, 'Test')",
                (auth.user_id, auth.workspace_id, f"{auth.user_id}@example.test"),
            )
    return auths


def _confirm(client, line, category, property_id) -> str:
    body = {
        "allocation_set": {
            "transaction_id": line["id"],
            "allocations": [
                {"amount": line["amount"], "category": category, "property_id": property_id}
            ],
            "method": "user",
            "confidence": "1.000",
        },
        "learn_rule": False,
    }
    answered = ok(client.put(f"/api/transactions/{line['id']}/allocations", json=body))
    (allocation,) = answered["allocations"]
    assert allocation["status"] == "confirmed"
    return allocation["id"]


def _ids(line) -> list[tuple[str, str | None]]:
    return [(s["kind"], s["id"]) for s in line["sources"]]


@pytest.fixture
def booked(client_a) -> dict:
    """The flat (bought 1 May 2024, no price split), the camt fixture imported on its rental
    account, and two lines confirmed for it: a repair and an other income."""
    setup = flat(client_a)
    pid = setup["property"]["id"]
    account = create(
        client_a,
        "/api/accounts",
        {
            "label": "Mietkonto",
            "bank": "Sparkasse",
            "iban": SAMPLE_IBAN,
            "opening_balance": "0.00",
            "opening_balance_on": "2026-03-31",
        },
    )
    imported = client_a.post(
        f"/api/accounts/{account['id']}/imports",
        files={"file": ("umsaetze.zip", ZIP, "application/zip")},
    )
    assert ok(imported, 201)["status"] == "reconciled"
    lines = ok(client_a.get(f"/api/accounts/{account['id']}/transactions"))
    assert len(lines) == 22  # the fixture's lines, all booked in 2026
    repair = next(x for x in lines if x["amount"] == "-360.18")  # 30 Jun 2026
    income = next(x for x in lines if x["amount"] == "241.58")  # 30 Jun 2026, Partei A
    return {
        "pid": pid,
        "repair": repair,
        "income": income,
        "repair_id": _confirm(client_a, repair, "repairs", pid),
        "income_id": _confirm(client_a, income, "other_income", pid),
    }


def test_the_real_draft_shows_confirmed_lines_with_their_sources(client_a, booked):
    pid, repair_id, income_id = booked["pid"], booked["repair_id"], booked["income_id"]
    response = _draft(client_a, pid, tax_year=2026)
    body = ok(response)
    by_key = {line["key"]: line for line in body["lines"]}
    assert by_key["wk.maintenance"]["amount"] == "360.18"
    assert ("allocation", repair_id) in _ids(by_key["wk.maintenance"])
    assert by_key["income.other"]["amount"] == "241.58"
    assert ("allocation", income_id) in _ids(by_key["income.other"])
    assert (body["totals"]["income"], body["totals"]["costs"]) == ("241.58", "360.18")
    assert body["totals"]["result"] == "-118.60"
    codes = {w["code"] for w in body["warnings"]}
    assert {"income.other_review", "afa.no_split", "draft.open_lines_excluded"} <= codes
    # The 20 lines nobody answered are left out and counted, not booked.
    assert body["excluded_open"]["count"] == 20
    # Statements reconciled through 6 Nov 2026: January to October of twelve months owned.
    assert (body["coverage"]["months_owned"], body["coverage"]["months_covered"]) == (12, 10)
    # A counterparty is at most its masked IBAN (D5): no name, full IBAN or purpose text.
    text = response.text
    assert "Partei A" not in text and "DE16100000000000001001" not in text
    assert "Verwendungszweck" not in text and SAMPLE_IBAN not in text
    # The year before has none of 2026's payments (its Hausgeld line may still be provisional).
    earlier = ok(_draft(client_a, pid, tax_year=2025))
    sourced = {ref for line in earlier["lines"] for ref in _ids(line)}
    assert not sourced & {("allocation", repair_id), ("allocation", income_id)}
    assert earlier["totals"]["income"] == "0.00"


# --- D140: "Als Miete buchen" on an Einnahme ohne Zuordnung ---------------------------------

_DRAFT_FIELDS = (
    "amount",
    "category",
    "property_id",
    "unit_id",
    "tenancy_id",
    "loan_id",
    "service_period_start",
    "service_period_end",
    "recurring",
    "document_id",
)


def _rebook_as_rent(client, transaction_id: str, allocation_id: str) -> dict:
    """What the to-do's button does (todos.tsx, D140): read the line's current rows, change
    the category of the cited allocation only, and send the whole set back through the
    existing answer command, without a learned rule."""
    view = ok(client.get(f"/api/transactions/{transaction_id}/allocations"))
    rows = view["allocations"]
    assert allocation_id in {row["id"] for row in rows}
    drafts = [
        {name: row[name] for name in _DRAFT_FIELDS}
        | ({"category": "rent_cold"} if row["id"] == allocation_id else {})
        for row in rows
    ]
    body = {
        "allocation_set": {
            "transaction_id": transaction_id,
            "allocations": drafts,
            "method": "user",
            "confidence": "1.000",
        },
        "learn_rule": False,
    }
    return ok(client.put(f"/api/transactions/{transaction_id}/allocations", json=body))


def test_an_other_income_part_rebooked_as_rent_lands_on_the_rent_row(client_a, booked):
    """The income line split in two other_income parts (the second with a service period);
    the button re-books one part as rent_cold without a tenancy: it moves to the flat's Z13
    row, Sonstige Einnahmen keep the other part with its to-do, and the change is a new
    transaction.reallocated event over the superseded rows (append-only)."""
    pid, line = booked["pid"], booked["income"]
    split = {
        "allocation_set": {
            "transaction_id": line["id"],
            "allocations": [
                {"amount": "200.00", "category": "other_income", "property_id": pid},
                {
                    "amount": "41.58",
                    "category": "other_income",
                    "property_id": pid,
                    "service_period_start": "2026-06-01",
                    "service_period_end": "2026-06-30",
                },
            ],
            "method": "user",
            "confidence": "1.000",
        },
        "learn_rule": False,
    }
    before = ok(client_a.put(f"/api/transactions/{line['id']}/allocations", json=split))
    part = next(a for a in before["allocations"] if a["amount"] == "41.58")
    draft = ok(_draft(client_a, pid, tax_year=2026))
    reviews = [w for w in draft["warnings"] if w["code"] == "income.other_review"]
    assert sorted(w["params"]["amount"] for w in reviews) == ["200.00", "41.58"]

    after = _rebook_as_rent(client_a, line["id"], part["id"])
    rows = {a["amount"]: a for a in after["allocations"]}
    assert set(rows) == {"200.00", "41.58"}
    rent = rows["41.58"]
    assert (rent["category"], rent["status"], rent["tenancy_id"]) == (
        "rent_cold",
        "confirmed",
        None,
    )
    assert (rent["property_id"], rent["service_period_start"], rent["service_period_end"]) == (
        pid,
        "2026-06-01",
        "2026-06-30",
    )
    assert rows["200.00"]["category"] == "other_income"
    assert after["rule"] is None  # no rule books the payer's later lines as rent

    body = ok(_draft(client_a, pid, tax_year=2026))
    by_key = {line_["key"]: line_ for line_ in body["lines"]}
    assert by_key["income.rent_total"]["amount"] == "41.58"
    assert ("allocation", rent["id"]) in _ids(by_key["income.rent_total"])
    assert by_key["income.other"]["amount"] == "200.00"
    (row,) = body["unit_rows"]
    assert (row["wohnung"], row["id"], row["amount"]) == ("property", pid, "41.58")
    reviews = [w for w in body["warnings"] if w["code"] == "income.other_review"]
    assert [w["params"]["amount"] for w in reviews] == ["200.00"]
    assert body["totals"]["income"] == "241.58"  # moved between lines, not added

    events = ok(client_a.get(f"/api/events?entity_id={line['id']}"))
    reallocated = [e for e in events if e["type"] == "transaction.reallocated"]
    assert len(reallocated) == 2  # the split, then the re-booking
    last = max(reallocated, key=lambda e: e["seq"])
    assert set(last["payload"]["supersedes"]) == {a["id"] for a in before["allocations"]}
    categories = {p["amount"]: p["category"] for p in last["payload"]["allocations"]}
    assert categories == {"200.00": "other_income", "41.58": "rent_cold"}


def test_a_line_counted_as_rent_before_the_handover_gets_a_to_do_to_book_it(client_a, booked):
    """D140 as amended (11 Nov 2026): the handover moves to 1 Jul 2026, so the 30 Jun
    other_income line is before it. Undecided: the pre-handover question only. After "Als Miete
    zählen": the draft counts it as rent and, since its bank line still says Sonstige Einnahme,
    raises income.other_review marked counted_as_rent. Booked as rent_cold (the to-do's button):
    the to-do is gone and no figure changes."""
    pid, line, income_id = booked["pid"], booked["income"], booked["income_id"]
    ok(
        client_a.post(
            f"/api/properties/{pid}/corrections/purchase-date", json={"new_date": "2026-07-01"}
        )
    )

    def view():
        body = ok(_draft(client_a, pid, tax_year=2026))
        codes = [w["code"] for w in body["warnings"]]
        reviews = [w for w in body["warnings"] if w["code"] == "income.other_review"]
        return body, codes, reviews

    _, codes, reviews = view()
    assert "income.pre_handover" in codes and reviews == []

    create(
        client_a,
        f"/api/properties/{pid}/tax-inputs",
        {"property_id": pid, "kind": "pre_handover_income", "value": {"treatment": "rent"}},
    )
    decided, codes, reviews = view()
    assert "income.pre_handover" not in codes
    (review,) = reviews
    assert (review["params"]["amount"], review["params"]["counted_as_rent"]) == ("241.58", "1")
    assert [(r["kind"], r["id"]) for r in review["refs"]] == [("allocation", income_id)]
    (row,) = decided["unit_rows"]
    assert (row["amount"], row["pre_handover"]) == ("241.58", "241.58")

    _rebook_as_rent(client_a, line["id"], income_id)
    rebooked, codes, reviews = view()
    assert reviews == [] and "income.pre_handover" not in codes
    (after,) = rebooked["unit_rows"]
    assert (after["amount"], after["pre_handover"]) == ("241.58", "241.58")
    assert rebooked["totals"] == decided["totals"]
    assert [ln for ln in rebooked["lines"] if ln["key"] != "income.rent_total"] == [
        ln for ln in decided["lines"] if ln["key"] != "income.rent_total"
    ]


# --- GET …/anlage-v/sources: what the sources drawer shows --------------------------------


def _sources(client, property_id, **params):
    return client.get(f"/api/properties/{property_id}/anlage-v/sources", params=params)


def test_the_sources_give_each_cited_payment_its_details(client_a, booked):
    pid = booked["pid"]
    response = _sources(client_a, pid, tax_year=2026)
    rows = {row["allocation_id"]: row for row in ok(response)}
    assert set(rows) == {booked["repair_id"], booked["income_id"]}
    repair = rows[booked["repair_id"]]
    assert (repair["booking_date"], repair["amount"], repair["category"]) == (
        "2026-06-30",
        "-360.18",
        "repairs",
    )
    assert repair["transaction_id"] == booked["repair"]["id"]
    assert repair["property_id"] == pid
    income = rows[booked["income_id"]]
    assert (income["amount"], income["category"]) == ("241.58", "other_income")
    assert income["counterparty_iban_masked"] is not None
    # Every payment a draft line cites is in the list.
    cited = {
        s["id"]
        for line in ok(_draft(client_a, pid, tax_year=2026))["lines"]
        for s in line["sources"]
        if s["kind"] == "allocation"
    }
    assert cited <= set(rows)


def test_a_counted_repair_without_its_bill_says_the_bill_is_missing(client_a, booked):
    """Phase 10 §7.13 (c) 4 (D315): a repair the draft counts with no Beleg linked is
    receipt_missing (the drawer's „Rechnung fehlt“, the checklist's cost_receipt entry); an
    income line never is."""
    rows = {
        row["allocation_id"]: row for row in ok(_sources(client_a, booked["pid"], tax_year=2026))
    }
    repair, income = rows[booked["repair_id"]], rows[booked["income_id"]]
    assert repair["document_id"] is None and repair["receipt_missing"] is True
    assert income["receipt_missing"] is False
    # §7.13 follow-up: every payment says what proves it.
    assert (repair["receipt"], repair["proof"]) == ("missing", "bill")
    assert (income["receipt"], income["proof"]) == ("bank", "bank_statement")
    assert income["proof_document_id"] is None and income["proof_unassigned"] is False


def test_the_sources_carry_no_name_iban_or_purpose_text(client_a, booked):
    response = _sources(client_a, booked["pid"], tax_year=2026)
    text = response.text
    assert "Partei" not in text  # the counterparty names
    assert "DE16100000000000001001" not in text and "DE86100000000000001002" not in text
    assert SAMPLE_IBAN not in text
    assert "Verwendungszweck" not in text  # the purpose texts
    assert "hmac" not in text
    for row in ok(response):
        assert {"booking_date", "amount", "category", "counterparty_iban_masked"} <= set(row)
        assert not {"counterparty_name", "purpose", "counterparty_iban"} & set(row)


def test_the_sources_refuse_the_years_the_draft_refuses(client_a):
    pid = flat(client_a)["property"]["id"]
    for year, code in ((2023, "tax.year_not_available"), (2024, "tax.no_rule_set")):
        response = _sources(client_a, pid, tax_year=year)
        assert response.status_code == 422
        assert response.json()["code"] == code
    assert _sources(client_a, pid).status_code == 422  # the year is required


def test_another_workspaces_property_has_no_sources(client_a, client_b, booked):
    for client, property_id in ((client_b, booked["pid"]), (client_a, str(uuid4()))):
        response = _sources(client, property_id, tax_year=2026)
        assert response.status_code == 404
        assert response.json()["error"] == "not_found"
        assert booked["repair_id"] not in response.text


# Phase 6 D161 (review F5): a bill of the flat paid from a private account. Its line is the
# bill's proof and a source of the private_cost row's draft line, so the sources drawer must
# resolve it too, as a payment with its masked IBAN only.
CRAFTSMAN_IBAN = "DE19100000000000000074"  # Bundesbank test bank code 10000000


def test_the_sources_resolve_a_private_line_the_draft_cites(client_a, app_engine, auth_a):
    world = World(app_engine, auth_a.workspace_id, now=PRIVATE_NOW)
    with workspace_transaction(world.engine, world.ws) as conn:
        bill = world._document_row(conn, type="invoice", subtype=None, title="Rechnung")
    row = world.cmd(
        create_tax_input,
        world.property_id,
        TaxInputCreate.model_validate(
            {
                "property_id": str(world.property_id),
                "kind": "private_cost",
                "tax_year": 2026,
                "document_id": str(bill),
                "value": {"cost_class": "other", "label": "Rechnung Sanitär", "amount": "595.00"},
            }
        ),
    )
    line = Private(world).line(
        date(2026, 9, 10), "-595.00", name="Sanitär Beispiel GmbH", iban=CRAFTSMAN_IBAN
    )
    world.cmd(
        allocations.record_set,
        AllocationSet(
            transaction_id=line,
            allocations=[
                AllocationDraft(
                    amount=Decimal("-595.00"),
                    category=AllocationCategory.HH_PROPERTY_COST,
                    property_id=world.property_id,
                    document_id=bill,
                )
            ],
            method=AllocationMethod.USER,
            confidence=Decimal("1.000"),
        ),
        confirm=True,
        auto=False,
    )
    pid = str(world.property_id)

    draft = ok(_draft(client_a, pid, tax_year=2026))
    [cost_line] = [ln for ln in draft["lines"] if ("tax_input", str(row.id)) in _ids(ln)]
    cited = {s["id"] for s in cost_line["sources"] if s["kind"] == "allocation"}
    assert len(cited) == 1  # the private line, never summed: the row's amount stands
    assert cost_line["amount"] == "595.00"

    response = _sources(client_a, pid, tax_year=2026)
    rows = {r["allocation_id"]: r for r in ok(response)}
    assert cited <= set(rows)
    [proof] = [rows[i] for i in cited]
    assert proof["transaction_id"] == str(line)
    assert (proof["amount"], proof["category"]) == ("-595.00", "hh_property_cost")
    assert proof["document_id"] == str(bill)
    assert proof["counterparty_iban_masked"] is not None
    assert CRAFTSMAN_IBAN not in response.text and "Sanitär Beispiel" not in response.text


def test_the_average_s_rows_name_their_bookings(client_a, booked, app_engine, auth_a):
    """§7.47 8 (D641): each row behind the flat's average lists the booked rows it sums, with
    the bank line's account and day; the rows add up to the average. The card read on a fixed
    day of 2026, the year the camt fixture's lines are booked in."""
    from hausbuch.services.property_card import property_card

    with workspace_transaction(app_engine, auth_a.workspace_id) as conn:
        card = property_card(conn, UUID(booked["pid"]), today=date(2026, 12, 11))
    average = card.month_average
    assert average is not None
    by_key = {p.key.value: p for p in average.parts}
    [income] = by_key["other_income"].bookings
    assert str(income.allocation_id) == booked["income_id"]
    assert (income.account_label, income.booking_date) == ("Mietkonto", date(2026, 6, 30))
    assert income.amount == Decimal("241.58")
    [repair] = by_key["other_costs"].bookings
    assert str(repair.allocation_id) == booked["repair_id"]
    assert repair.amount == Decimal("-360.18") and repair.transaction_id is not None
    assert sum((p.year_amount for p in average.parts), Decimal(0)) == average.year_net_cash
    assert sum((p.per_month for p in average.parts), Decimal(0)) == average.per_month
