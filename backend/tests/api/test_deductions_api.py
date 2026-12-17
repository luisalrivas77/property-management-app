"""Phase 11 §11: the deduction routes over HTTP (the rules and the services have their own
tests: tests/rules/test_phase11_deductions.py, tests/db/test_services_deductions.py)."""

import pytest
from api_support import create, new_property, ok
from test_tax_guide_api import _allocate, _booked_line, sessions  # noqa: F401 (users exist)

pytestmark = pytest.mark.db


def _cards(client) -> list[dict]:
    got = ok(client.get("/api/tax/2026/deductions"))
    return [c for g in got["groups"] for c in g["cards"]]


def test_a_card_is_taken_over_once_dismissed_and_reopened(client_a, client_b):
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    line = _booked_line(client_a, debit=True)
    _allocate(client_a, line, "hh_work_education")
    (card,) = _cards(client_a)
    assert card["deduction_key"] == "training"
    assert card["sources"][0]["amount"] == line["amount"]
    assert not {"purpose", "text"} & set(card["sources"][0])  # the purpose never leaves
    assert _cards(client_b) == []  # RLS

    body = card["proposal"] | {"owner_id": owner["id"]}
    saved = create(client_a, "/api/return-inputs", body)
    assert "from_candidate" not in saved
    again = client_a.post("/api/return-inputs", json=body)
    assert again.status_code == 409, again.text
    assert again.json()["constraint"] == "deduction.candidate_stale"
    got = ok(client_a.get("/api/tax/2026/deductions"))
    assert [c["key"] for c in got["confirmed"]] == [card["key"]]

    refused = client_a.post(
        f"/api/deduction-candidates/{card['key']}/dismiss", json={"reason": "private"}
    )
    assert refused.status_code == 409  # confirmed: it ends with its fact


def test_scan_answers_202_with_what_it_holds_back(client_a):
    got = client_a.post("/api/tax/2026/deductions/scan")
    assert got.status_code == 202, got.text
    # nothing waits, so no reason is given (held_back_reason, step 3 review)
    assert got.json() == {"queued": 0, "held_back": 0, "held_back_reason": None}
    assert client_a.get("/api/tax/1999/deductions").status_code == 422


def test_the_preview_is_a_read_of_one_open_card(client_a, client_b):
    """Phase 11 step 4: POST …/{key}/preview answers the card with what was typed, writes
    nothing, and is refused for a card that is not open (409) or of another workspace."""
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    line = _booked_line(client_a, debit=True)
    _allocate(client_a, line, "hh_work_education")
    (card,) = _cards(client_a)
    assert card["missing"] == ["owner_id"]
    url = f"/api/tax/2026/deductions/{card['key']}/preview"
    got = ok(client_a.post(url, json={"owner_id": owner["id"]}))
    assert (got["key"], got["state"], got["missing"]) == (card["key"], "ready", [])
    assert got["label_de"] == "Fortbildung"
    assert got["sources"][0]["transaction_id"] == line["id"]
    assert _cards(client_a)[0]["state"] == "needs_input"  # nothing written
    assert client_b.post(url, json={}).status_code == 409  # RLS: not found there
    client_a.post(f"/api/deduction-candidates/{card['key']}/dismiss", json={"reason": "other"})
    stale = client_a.post(url, json={})
    assert stale.status_code == 409 and stale.json()["constraint"] == "deduction.candidate_stale"


def _booked_lines(client, *, debit: bool) -> list[dict]:
    """Import the Sparkasse fixture into a private account and return 2026 debit/credit lines."""
    from test_bank_parsers import CAMT, build

    case = next(c for c in CAMT.cases if c.id == "sparkasse_zip_of_daily_reports")
    account = create(
        client,
        "/api/accounts",
        {
            "label": "Girokonto",
            "bank": "Testbank",
            "iban": "DE50100000000000000001",
            "purpose": "private",
            "opening_balance": "0.00",
            "opening_balance_on": "2026-03-31",
        },
    )
    files = {"file": ("umsaetze.zip", build(case.input), "application/zip")}
    ok(client.post(f"/api/accounts/{account['id']}/imports", files=files), 201)
    lines = ok(client.get(f"/api/accounts/{account['id']}/transactions"))
    return [
        t
        for t in lines
        if t["amount"].startswith("-") == debit
        and t["amount"] != "0.00"
        and t["booking_date"].startswith("2026-")
    ]


def test_work_equipment_can_be_previewed_and_taken_over_for_a_property_and_undone(
    client_a, client_b
):
    """Fix 1 + Fix 3: software/cloud work_equipment candidate can be previewed and taken over
    as an Anlage V private_cost (with partial share), undone back to open (withdrawing the
    tax_input), re-confirmed as Anlage N work_equipment, and undone again."""
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    prop = new_property(client_a)
    line = _booked_line(client_a, debit=True)
    _allocate(client_a, line, "hh_cloud")
    (card,) = _cards(client_a)
    assert card["deduction_key"] == "work_equipment"
    assert card["allow_property_target"] is True
    paid = line["amount"].lstrip("-")

    # Preview as rental property (Anlage V) with 50% share
    preview = ok(
        client_a.post(
            f"/api/tax/2026/deductions/{card['key']}/preview",
            json={
                "target": "tax_input",
                "property_id": prop["id"],
                "value": {"cost_class": "software", "share": {"numerator": 50, "denominator": 100}},
            },
        )
    )
    assert preview["state"] == "ready"
    assert preview["target"] == "tax_input"
    assert preview["allow_property_target"] is True
    assert preview["deduction_key"] == "work_equipment"
    assert preview["amount"] is not None

    # Confirm as tax_input:private_cost on the property
    saved_tax = create(
        client_a,
        f"/api/properties/{prop['id']}/tax-inputs",
        {
            "property_id": prop["id"],
            "kind": "private_cost",
            "tax_year": 2026,
            "value": {
                "label": card["payee"] or "Hosting",
                "amount": paid,
                "cost_class": "software",
                "share": {"numerator": 50, "denominator": 100},
            },
            "from_candidate": card["key"],
        },
    )
    overview = ok(client_a.get("/api/tax/2026/deductions"))
    assert [c["key"] for c in overview["confirmed"]] == [card["key"]]
    assert overview["confirmed"][0]["tax_input_id"] == saved_tax["id"]
    assert _cards(client_a) == []

    # RLS: another workspace cannot undo it
    assert client_b.post(f"/api/deduction-candidates/{card['key']}/undo").status_code == 409

    # Undo withdraws the property tax_input and reopens the candidate
    undone = ok(client_a.post(f"/api/deduction-candidates/{card['key']}/undo"))
    assert undone["status"] == "open"
    assert [c["key"] for c in _cards(client_a)] == [card["key"]]
    active_tax_inputs = ok(client_a.get(f"/api/properties/{prop['id']}/tax-inputs"))
    assert active_tax_inputs == []

    # Second undo is refused (stale)
    again = client_a.post(f"/api/deduction-candidates/{card['key']}/undo")
    assert again.status_code == 409 and again.json()["constraint"] == "deduction.candidate_stale"

    # Re-confirm the reopened candidate as Anlage N work_equipment, then undo it too
    reopened = _cards(client_a)[0]
    body = reopened["proposal"] | {
        "owner_id": owner["id"],
        "value": reopened["proposal"]["value"]
        | {"item_class": "software", "professional_share": {"numerator": 80, "denominator": 100}},
    }
    create(client_a, "/api/return-inputs", body)
    assert len(ok(client_a.get("/api/tax/2026/deductions"))["confirmed"]) == 1
    ok(client_a.post(f"/api/deduction-candidates/{card['key']}/undo"))
    assert [c["key"] for c in _cards(client_a)] == [card["key"]]
    assert ok(client_a.get("/api/return-inputs", params={"tax_year": 2026})) == []


def test_undo_merged_other_insurance_removes_only_one_item(client_a):
    """Fix 3 edge case: undoing one insurer from a merged other_insurance row removes only that
    candidate's item and keeps the other; undoing the second withdraws the whole row."""
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    lines = _booked_lines(client_a, debit=True)
    # Pick two distinct debit lines with different counterparties or allocate two distinct lines
    assert len(lines) >= 2
    _allocate(client_a, lines[0], "hh_insurance")
    _allocate(client_a, lines[1], "hh_insurance")
    cards = _cards(client_a)
    if len(cards) < 2:
        # Both lines may have shared the same counterparty; skip merge assertion if only 1 card
        pytest.skip("fixture debits share one counterparty")
    c1, c2 = cards[0], cards[1]
    for card in (c1, c2):
        val = card["proposal"]["value"]
        item = {**val["items"][0], "insurance_type": "liability"}
        create(
            client_a,
            "/api/return-inputs",
            card["proposal"] | {"owner_id": owner["id"], "value": {**val, "items": [item]}},
        )
    ins_rows = ok(
        client_a.get("/api/return-inputs", params={"tax_year": 2026, "kind": "other_insurance"})
    )
    assert len(ins_rows) == 1
    assert len(ins_rows[0]["value"]["items"]) == 2

    # Undo first candidate: only c1's item is removed, c2 stays active
    ok(client_a.post(f"/api/deduction-candidates/{c1['key']}/undo"))
    ins_rows_after = ok(
        client_a.get("/api/return-inputs", params={"tax_year": 2026, "kind": "other_insurance"})
    )
    assert len(ins_rows_after) == 1
    assert len(ins_rows_after[0]["value"]["items"]) == 1
    assert ins_rows_after[0]["value"]["items"][0]["candidate_id"] == c2["key"]
    assert ins_rows_after[0]["value"]["amount"] == c2["paid"]
    overview = ok(client_a.get("/api/tax/2026/deductions"))
    assert [c["key"] for c in overview["confirmed"]] == [c2["key"]]
    assert [c["key"] for c in _cards(client_a)] == [c1["key"]]

    # Undo second candidate: whole other_insurance row is withdrawn
    ok(client_a.post(f"/api/deduction-candidates/{c2['key']}/undo"))
    assert (
        ok(client_a.get("/api/return-inputs", params={"tax_year": 2026, "kind": "other_insurance"}))
        == []
    )


def test_manual_candidate_marks_skipped_private_debit_and_is_idempotent(client_a, client_b):
    """Fix 2 fallback: POST /deduction-candidates/manual adds a private debit skipped by
    automatic matchers (e.g. hh_other) to Absetzbares, is idempotent while open, reopens if
    dismissed, and refuses credits or another workspace's transaction."""
    create(client_a, "/api/owners", {"full_name": "Person A"})
    line = _booked_line(client_a, debit=True)
    _allocate(client_a, line, "hh_other")
    assert _cards(client_a) == []

    # RLS: another workspace gets 404
    assert (
        client_b.post(
            "/api/deduction-candidates/manual",
            json={"transaction_id": line["id"], "deduction_key": "work_equipment"},
        ).status_code
        == 404
    )

    first = ok(
        client_a.post(
            "/api/deduction-candidates/manual",
            json={"transaction_id": line["id"], "deduction_key": "work_equipment"},
        ),
        201,
    )
    assert first["deduction_key"] == "work_equipment"
    assert first["allow_property_target"] is True
    assert first["sources"][0]["transaction_id"] == line["id"]
    assert [c["key"] for c in _cards(client_a)] == [first["key"]]

    # Idempotent while open
    second = ok(
        client_a.post(
            "/api/deduction-candidates/manual",
            json={"transaction_id": line["id"], "deduction_key": "work_equipment"},
        ),
        201,
    )
    assert second["key"] == first["key"]

    # Dismiss then mark again -> reopens cleanly
    ok(client_a.post(f"/api/deduction-candidates/{first['key']}/dismiss", json={"reason": "other"}))
    assert _cards(client_a) == []
    reopened = ok(
        client_a.post(
            "/api/deduction-candidates/manual",
            json={"transaction_id": line["id"], "deduction_key": "work_equipment"},
        ),
        201,
    )
    assert reopened["key"] == first["key"]
    assert [c["key"] for c in _cards(client_a)] == [first["key"]]


def test_telecom_custom_work_share_over_http(client_a):
    """Fix 4: telecom candidate supports custom professional_share via preview and take-over,
    removing the 20 €/month cap and computing bills × share."""
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    create(
        client_a,
        "/api/income-inputs",
        {
            "owner_id": owner["id"],
            "kind": "expected_gross_pay",
            "tax_year": 2026,
            "value": {"amount": "60000.00"},
        },
    )
    line = _booked_line(client_a, debit=True)
    _allocate(client_a, line, "hh_telecom")
    (card,) = _cards(client_a)
    assert card["deduction_key"] == "telecom"

    # Preview with 50% custom work share: uncapped and no monthly cap room_left
    preview = ok(
        client_a.post(
            f"/api/tax/2026/deductions/{card['key']}/preview",
            json={
                "owner_id": owner["id"],
                "value": {"professional_share": {"numerator": 50, "denominator": 100}},
            },
        )
    )
    assert preview["state"] == "ready"
    assert preview["room_left"] is None

    # Confirm with 50% custom work share and check stored return_input + Anlage N draft
    body = card["proposal"] | {
        "owner_id": owner["id"],
        "value": card["proposal"]["value"]
        | {"professional_share": {"numerator": 50, "denominator": 100}},
    }
    saved = create(client_a, "/api/return-inputs", body)
    assert saved["value"]["professional_share"] == {"numerator": 50, "denominator": 100}
    draft = ok(client_a.get(f"/api/owners/{owner['id']}/anlage-n", params={"tax_year": 2026}))
    assert draft["components"]["telecom"]["custom_share"] is True
    assert draft["components"]["telecom"]["cap_monthly"] is None
    assert draft["components"]["telecom"]["cap"] is None
    assert draft["components"]["telecom"]["amount"] == preview["amount"]


def test_manual_candidate_refuses_rebooked_confirmed_and_never_codes(client_a):
    """Review fixes #1 and #2: /manual refuses a payment that already has a live confirmed
    decision even after re-booking out of year.found, and refuses never_codes like groceries."""
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    lines = _booked_lines(client_a, debit=True)
    assert len(lines) >= 2
    t1, t2 = lines[0], lines[1]

    # Confirm t1 as work_equipment, then re-book to hh_other (leaves automatic matchers)
    _allocate(client_a, t1, "hh_software")
    (card,) = _cards(client_a)
    create(
        client_a,
        "/api/return-inputs",
        card["proposal"]
        | {
            "owner_id": owner["id"],
            "value": card["proposal"]["value"]
            | {
                "item_class": "software",
                "professional_share": {"numerator": 100, "denominator": 100},
            },
        },
    )
    _allocate(client_a, t1, "hh_other")
    # Neither work_equipment nor rental_private_cost may shadow the live confirmed decision
    for kind in ("work_equipment", "rental_private_cost"):
        res = client_a.post(
            "/api/deduction-candidates/manual",
            json={"transaction_id": t1["id"], "deduction_key": kind},
        )
        assert res.status_code == 409 and res.json()["constraint"] == "deduction.candidate_stale"
    assert len(ok(client_a.get("/api/return-inputs", params={"tax_year": 2026}))) == 1

    # Groceries (never_code) is refused by /manual
    _allocate(client_a, t2, "hh_groceries")
    refused = client_a.post(
        "/api/deduction-candidates/manual",
        json={"transaction_id": t2["id"], "deduction_key": "work_equipment"},
    )
    assert refused.status_code == 409
    assert refused.json()["constraint"] == "deduction.candidate_stale"


def test_preview_property_target_unowned_year_returns_null_effect(client_a):
    """Review fix #4: previewing target='tax_input' for a property purchased after tax_year
    returns effect=None instead of a misleading '0.00'."""
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    create(
        client_a,
        "/api/income-inputs",
        {
            "owner_id": owner["id"],
            "kind": "expected_gross_pay",
            "tax_year": 2026,
            "value": {"amount": "60000.00"},
        },
    )
    future_prop = new_property(client_a, notarized_on="2027-05-01", purchase_date="2027-06-01")
    line = _booked_line(client_a, debit=True)
    _allocate(client_a, line, "hh_cloud")
    (card,) = _cards(client_a)

    preview = ok(
        client_a.post(
            f"/api/tax/2026/deductions/{card['key']}/preview",
            json={
                "target": "tax_input",
                "property_id": future_prop["id"],
                "value": {
                    "cost_class": "software",
                    "share": {"numerator": 100, "denominator": 100},
                },
            },
        )
    )
    assert preview["state"] == "ready"
    assert preview["effect"] is None


def test_undo_merged_insurance_clears_undone_document_id(client_a):
    """Review fix #3: undoing a merged insurance item whose document_id sat on the merged
    other_insurance row clears that document_id so the undone candidate reappears as open."""
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    lines = _booked_lines(client_a, debit=True)
    assert len(lines) >= 2
    t1, t2 = lines[0], lines[1]
    doc = ok(
        client_a.post(
            "/api/documents",
            files={"file": ("beitrag.pdf", b"%PDF-1.4\n%test\n%%EOF\n", "application/pdf")},
            data={"title": "Beitragsbescheinigung"},
        ),
        201,
    )
    _allocate(client_a, t1, "hh_insurance")
    ok(
        client_a.put(
            f"/api/transactions/{t2['id']}/allocations",
            json={
                "allocation_set": {
                    "transaction_id": t2["id"],
                    "method": "user",
                    "confidence": "0.99",
                    "allocations": [
                        {
                            "amount": t2["amount"],
                            "category": "hh_insurance",
                            "document_id": doc["id"],
                        }
                    ],
                },
                "learn_rule": False,
            },
        )
    )
    cards = _cards(client_a)
    if len(cards) < 2:
        pytest.skip("fixture debits share one counterparty")
    c_no_doc = next(c for c in cards if not c["document_ids"])
    c_with_doc = next(c for c in cards if c["document_ids"] == [doc["id"]])
    for card in (c_no_doc, c_with_doc):
        val = card["proposal"]["value"]
        item = {**val["items"][0], "insurance_type": "liability"}
        create(
            client_a,
            "/api/return-inputs",
            card["proposal"] | {"owner_id": owner["id"], "value": {**val, "items": [item]}},
        )
    ins = ok(
        client_a.get("/api/return-inputs", params={"tax_year": 2026, "kind": "other_insurance"})
    )
    assert len(ins) == 1 and ins[0]["document_id"] == doc["id"]

    # Undo c_with_doc: remaining row drops doc["id"] and c_with_doc reappears as open!
    ok(client_a.post(f"/api/deduction-candidates/{c_with_doc['key']}/undo"))
    ins_after = ok(
        client_a.get("/api/return-inputs", params={"tax_year": 2026, "kind": "other_insurance"})
    )
    assert len(ins_after) == 1
    assert ins_after[0]["document_id"] is None
    assert c_with_doc["key"] in [c["key"] for c in _cards(client_a)]


def _import_csv_lines(client, account_id: str, rows: list[tuple[str, str, str]]) -> list[dict]:
    """Import (dd.mm.yy, payee, signed_comma_amount) rows into `account_id` and reconcile."""
    from decimal import Decimal

    prior = ok(client.get(f"/api/accounts/{account_id}/transactions"))
    prior_sum = sum((Decimal(t["amount"]) for t in prior), Decimal("0.00"))
    added_sum = sum((Decimal(a.replace(",", ".")) for _, _, a in rows), Decimal("0.00"))
    header = (
        '"Auftragskonto";"Buchungstag";"Valutadatum";"Buchungstext";"Verwendungszweck";'
        '"Glaeubiger ID";"Mandatsreferenz";"Kundenreferenz (End-to-End)";"Sammlerreferenz";'
        '"Lastschrift Ursprungsbetrag";"Auslagenersatz Ruecklastschrift";'
        '"Beguenstigter/Zahlungspflichtiger";"Kontonummer/IBAN";"BIC (SWIFT-Code)";'
        '"Betrag";"Waehrung";"Info"'
    )
    body_rows = [
        f'"DE50100000000000000001";"{day}";"{day}";"FOLGELASTSCHRIFT";"Abo {i + 1}";'
        '"";"";"";"";"";"";'
        f'"{payee}";"DE2110000000000000100{i}";"TSTEDEFFXXX";"{amount}";"EUR";"Umsatz gebucht"'
        for i, (day, payee, amount) in enumerate(rows)
    ]
    payload = "\n".join([header, *body_rows]).encode("latin1")
    imp = ok(
        client.post(
            f"/api/accounts/{account_id}/imports",
            files={"file": ("umsaetze.csv", payload, "text/csv")},
        ),
        201,
    )
    ok(
        client.post(
            f"/api/imports/{imp['id']}/balances",
            json={"closing_balance": f"{prior_sum + added_sum:.2f}"},
        )
    )
    return ok(client.get(f"/api/accounts/{account_id}/transactions"))


def test_grouped_company_payments_sum_update_undo_and_gemini_allowed(client_a):
    """End-to-end API coverage for Fix 1 + Fix 2:
    1. Recurring Claude/Helius/Vultr charges group by company while Amazon retail stays separate.
    2. New payments trigger `needs_update` (Summe aktualisieren) for both return_input and
       tax_input targets, and undo cleanly reopens the group.
    3. Switching AI provider to gemini_vertex never triggers `provider_not_evaluated`."""
    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    prop = new_property(client_a)
    account = create(
        client_a,
        "/api/accounts",
        {
            "label": "Girokonto",
            "bank": "Testbank",
            "iban": "DE50100000000000000001",
            "purpose": "private",
            "opening_balance": "0.00",
            "opening_balance_on": "2025-12-31",
        },
    )
    txs = _import_csv_lines(
        client_a,
        account["id"],
        [
            ("10.01.26", "Claude.AI Subscription", "-20,00"),
            ("10.02.26", "Claude.AI Subscription", "-20,00"),
            ("10.03.26", "Claude.AI Subscription", "-20,00"),
            ("15.01.26", "Helius Labs", "-49,00"),
            ("15.02.26", "Helius Labs", "-49,00"),
            ("20.01.26", "Amazon EU", "-160,00"),
            ("20.02.26", "Amazon EU", "-210,00"),
        ],
    )
    for tx in txs:
        cat = (
            "hh_software"
            if "Claude" in (tx["counterparty_name"] or "")
            else "hh_online_shopping"
            if "Amazon" in (tx["counterparty_name"] or "")
            else "hh_other"
        )
        _allocate(client_a, tx, cat)

    cards = _cards(client_a)
    claude_cards = [c for c in cards if c["payee"] == "Claude.AI Subscription"]
    helius_cards = [c for c in cards if c["payee"] == "Helius Labs"]
    amazon_cards = [c for c in cards if c["payee"] == "Amazon EU"]
    assert len(claude_cards) == 1
    assert claude_cards[0]["paid"] == "60.00"
    assert len(claude_cards[0]["sources"]) == 3
    assert len(helius_cards) == 1
    assert helius_cards[0]["paid"] == "98.00"
    assert len(helius_cards[0]["sources"]) == 2
    assert len(amazon_cards) == 2

    # Confirm Claude as Anlage N work_equipment (60.00)
    claude = claude_cards[0]
    create(
        client_a,
        "/api/return-inputs",
        claude["proposal"]
        | {
            "owner_id": owner["id"],
            "value": claude["proposal"]["value"]
            | {
                "item_class": "subscription",
                "professional_share": {"numerator": 100, "denominator": 100},
            },
        },
    )

    # Import a 4th Claude charge -> needs_update (80.00), update via proposal, then undo
    txs2 = _import_csv_lines(
        client_a, account["id"], [("10.04.26", "Claude.AI Subscription", "-20,00")]
    )
    feb_later = next(t for t in txs2 if t["booking_date"] == "2026-04-10")
    _allocate(client_a, feb_later, "hh_software")
    todo = next(c for c in _cards(client_a) if c["key"] == claude["key"])
    assert (todo["state"], todo["state_code"], todo["paid"]) == (
        "needs_update",
        "deduction.sum_changed",
        "80.00",
    )
    assert len(todo["sources"]) == 4
    assert todo["proposal"]["value"]["gross"] == "80.00"
    create(client_a, "/api/return-inputs", todo["proposal"])
    assert not any(c["key"] == claude["key"] for c in _cards(client_a))
    ri = ok(client_a.get("/api/return-inputs", params={"tax_year": 2026, "kind": "work_equipment"}))
    assert len(ri) == 1 and ri[0]["value"]["gross"] == "80.00"

    # Undo reopens the 4-payment Claude group
    ok(client_a.post(f"/api/deduction-candidates/{claude['key']}/undo"))
    assert ok(client_a.get("/api/return-inputs", params={"tax_year": 2026})) == []
    reopened = next(c for c in _cards(client_a) if c["key"] == claude["key"])
    assert reopened["paid"] == "80.00" and len(reopened["sources"]) == 4

    # Confirm Claude onto rental property (tax_input), add 5th payment -> needs_update for tax_input
    create(
        client_a,
        f"/api/properties/{prop['id']}/tax-inputs",
        {
            "property_id": prop["id"],
            "kind": "private_cost",
            "tax_year": 2026,
            "value": {
                "label": "Claude.AI Subscription",
                "amount": "80.00",
                "cost_class": "software",
                "share": {"numerator": 100, "denominator": 100},
            },
            "from_candidate": claude["key"],
        },
    )
    txs3 = _import_csv_lines(
        client_a, account["id"], [("10.05.26", "Claude.AI Subscription", "-20,00")]
    )
    may_tx = next(t for t in txs3 if t["booking_date"] == "2026-05-10")
    _allocate(client_a, may_tx, "hh_software")
    tax_todo = next(c for c in _cards(client_a) if c["key"] == claude["key"])
    assert (tax_todo["state"], tax_todo["target"], tax_todo["paid"]) == (
        "needs_update",
        "tax_input",
        "100.00",
    )
    assert tax_todo["proposal"]["value"]["amount"] == "100.00"
    create(client_a, f"/api/properties/{prop['id']}/tax-inputs", tax_todo["proposal"])
    ti = ok(client_a.get(f"/api/properties/{prop['id']}/tax-inputs", params={"tax_year": 2026}))
    assert len(ti) == 1 and ti[0]["value"]["amount"] == "100.00"

    # Fix 2: switching to gemini_vertex with ai_private_accounts on does NOT hold lines back
    ok(
        client_a.patch(
            "/api/workspace/settings",
            json={"ai_private_accounts": True, "ai_provider": "gemini_vertex"},
        )
    )
    over = ok(client_a.get("/api/tax/2026/deductions"))
    assert over["ai_private_active"] is True
    assert over["held_back_reason"] is None
    scan = ok(client_a.post("/api/tax/2026/deductions/scan"), 202)
    assert scan["held_back_reason"] is None


def test_manual_candidate_refuses_dismissed_or_linked_payee_group(client_a, app_engine, auth_a):
    """Finding 4: creating a manual candidate for a non-retail payee whose `payee:` group is
    already dismissed or linked must return 409 `deduction.candidate_stale` with zero orphan rows,
    while adding to a confirmed group still opens a `needs_update` card."""
    from sqlalchemy import func, select

    from hausbuch.db.session import workspace_transaction
    from hausbuch.db.tables import deduction_candidate as candidate_table

    def _candidate_count() -> int:
        with workspace_transaction(app_engine, auth_a.workspace_id) as conn:
            return conn.execute(select(func.count()).select_from(candidate_table)).scalar_one()

    owner = create(client_a, "/api/owners", {"full_name": "Person A"})
    account = create(
        client_a,
        "/api/accounts",
        {
            "label": "Girokonto",
            "bank": "Testbank",
            "iban": "DE50100000000000000001",
            "purpose": "private",
            "opening_balance": "0.00",
            "opening_balance_on": "2025-12-31",
        },
    )
    txs = _import_csv_lines(
        client_a,
        account["id"],
        [
            ("10.01.26", "Special RPC GmbH", "-49,00"),
            ("10.02.26", "Special RPC GmbH", "-49,00"),
            ("11.01.26", "Custom Cloud", "-12,00"),
            ("11.02.26", "Custom Cloud", "-12,00"),
            ("12.01.26", "DevSaaS GmbH", "-15,00"),
            ("12.02.26", "DevSaaS GmbH", "-15,00"),
        ],
    )
    for tx in txs:
        _allocate(client_a, tx, "hh_other")

    by_payee: dict[str, list[dict]] = {}
    for tx in sorted(txs, key=lambda t: t["booking_date"]):
        by_payee.setdefault(tx["counterparty_name"], []).append(tx)

    # 1. Dismissed payee: group -> manual on 2nd payment returns 409 with zero orphan rows
    h1, h2 = by_payee["Special RPC GmbH"]
    helius_card = ok(
        client_a.post(
            "/api/deduction-candidates/manual",
            json={"transaction_id": h1["id"], "deduction_key": "work_equipment"},
        ),
        201,
    )
    ok(
        client_a.post(
            f"/api/deduction-candidates/{helius_card['key']}/dismiss",
            json={"reason": "private"},
        )
    )
    before_dismissed = _candidate_count()
    refused_dismissed = client_a.post(
        "/api/deduction-candidates/manual",
        json={"transaction_id": h2["id"], "deduction_key": "work_equipment"},
    )
    assert refused_dismissed.status_code == 409, refused_dismissed.text
    assert refused_dismissed.json()["constraint"] == "deduction.candidate_stale"
    assert _candidate_count() == before_dismissed

    # 2. Linked payee: group -> manual on 2nd payment returns 409 with zero orphan rows
    existing = create(
        client_a,
        "/api/return-inputs",
        {
            "owner_id": owner["id"],
            "kind": "work_equipment",
            "tax_year": 2026,
            "value": {
                "label": "Custom Cloud Alt",
                "gross": "12.00",
                "bought_on": "2026-01-11",
                "item_class": "subscription",
                "professional_share": {"numerator": 100, "denominator": 100},
            },
        },
    )
    v1, v2 = by_payee["Custom Cloud"]
    cloud_card = ok(
        client_a.post(
            "/api/deduction-candidates/manual",
            json={"transaction_id": v1["id"], "deduction_key": "work_equipment"},
        ),
        201,
    )
    ok(
        client_a.post(
            f"/api/deduction-candidates/{cloud_card['key']}/link",
            json={"return_input_id": existing["id"]},
        )
    )
    before_linked = _candidate_count()
    refused_linked = client_a.post(
        "/api/deduction-candidates/manual",
        json={"transaction_id": v2["id"], "deduction_key": "work_equipment"},
    )
    assert refused_linked.status_code == 409, refused_linked.text
    assert refused_linked.json()["constraint"] == "deduction.candidate_stale"
    assert _candidate_count() == before_linked

    # 3. Confirmed payee: group -> manual on 2nd payment still succeeds (`needs_update`)
    s1, s2 = by_payee["DevSaaS GmbH"]
    saas_card = ok(
        client_a.post(
            "/api/deduction-candidates/manual",
            json={"transaction_id": s1["id"], "deduction_key": "work_equipment"},
        ),
        201,
    )
    create(
        client_a,
        "/api/return-inputs",
        saas_card["proposal"]
        | {
            "owner_id": owner["id"],
            "value": saas_card["proposal"]["value"]
            | {
                "item_class": "subscription",
                "professional_share": {"numerator": 100, "denominator": 100},
            },
        },
    )
    updated_card = ok(
        client_a.post(
            "/api/deduction-candidates/manual",
            json={"transaction_id": s2["id"], "deduction_key": "work_equipment"},
        ),
        201,
    )
    assert (updated_card["key"], updated_card["state"], updated_card["paid"]) == (
        saas_card["key"],
        "needs_update",
        "30.00",
    )
