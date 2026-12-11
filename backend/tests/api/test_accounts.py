"""Accounts, statement imports and possible duplicates through the API (phase 2 step 3).

The service behaviour is covered in tests/db/test_services_statements.py; these check the
routes: status codes, the multipart import, the read shapes (no IBAN, no HMAC) and isolation.
"""

import pytest
from api_support import create, ok
from db.db_support import _admin
from test_bank_parsers import CAMT, CSV, build

pytestmark = pytest.mark.db

SAMPLE_IBAN = "DE50100000000000000001"
ZIP = build(next(c for c in CAMT.cases if c.id == "sparkasse_zip_of_daily_reports").input)
CSV_BYTES = build(next(c for c in CSV.cases if c.id == "sparkasse_export").input)
ACCOUNT = {
    "label": "Mietkonto",
    "bank": "Sparkasse",
    "iban": SAMPLE_IBAN,
    "opening_balance": "0.00",
    "opening_balance_on": "2026-03-31",
}


def _upload(client, account_id, data=ZIP, media_type="application/zip", name="umsaetze.zip"):
    return client.post(
        f"/api/accounts/{account_id}/imports", files={"file": (name, data, media_type)}
    )


def test_account_crud_never_returns_the_iban(client_a):
    account = create(client_a, "/api/accounts", ACCOUNT)
    assert account["iban_masked"] == "DE50 **** 0001"
    assert "iban" not in account and "iban_hmac" not in account
    assert ok(client_a.get("/api/accounts")) == [account]
    assert ok(client_a.get(f"/api/accounts/{account['id']}")) == account
    patched = ok(client_a.patch(f"/api/accounts/{account['id']}", json={"label": "Konto WE 3"}))
    assert patched["label"] == "Konto WE 3"
    response = client_a.post("/api/accounts", json=ACCOUNT)
    assert response.status_code == 409
    assert SAMPLE_IBAN not in response.text
    # A PATCH cannot change the IBAN.
    assert (
        client_a.patch(f"/api/accounts/{account['id']}", json={"iban": SAMPLE_IBAN}).status_code
        == 422
    )


def test_import_is_201_then_200_for_the_same_bytes(client_a):
    account = create(client_a, "/api/accounts", ACCOUNT)
    imported = ok(_upload(client_a, account["id"]), 201)
    assert imported["status"] == "reconciled" and imported["lines_new"] == 22
    assert ok(_upload(client_a, account["id"]), 200) == imported
    assert ok(client_a.get(f"/api/imports/{imported['id']}")) == imported
    assert ok(client_a.get(f"/api/accounts/{account['id']}/imports")) == [imported]

    lines = ok(client_a.get(f"/api/accounts/{account['id']}/transactions"))
    assert len(lines) == 22
    assert all("counterparty_iban_hmac" not in line and "raw" not in line for line in lines)
    window = ok(
        client_a.get(
            f"/api/accounts/{account['id']}/transactions",
            params={"booked_from": "2026-04-01", "booked_to": "2026-04-30"},
        )
    )
    assert window and all(line["booking_date"].startswith("2026-04") for line in window)


def test_the_format_is_sniffed_but_the_media_type_must_be_allowed(client_a):
    account = create(client_a, "/api/accounts", ACCOUNT)
    response = _upload(client_a, account["id"], media_type="application/octet-stream")
    assert response.status_code == 415
    # A ZIP declared as text/plain is still read as camt.
    assert ok(_upload(client_a, account["id"], media_type="text/plain"), 201)["format"] == "camt"


def test_an_unreadable_file_is_a_rule_violation(client_a):
    account = create(client_a, "/api/accounts", ACCOUNT)
    response = _upload(client_a, account["id"], b"hello", "text/plain", "x.txt")
    body = ok(response, 422)
    assert body["error"] == "rule_violation" and body["code"] == "statement.unknown_format"


def test_csv_balances_and_duplicates_through_the_api(client_a):
    account = create(client_a, "/api/accounts", ACCOUNT)
    from_csv = ok(_upload(client_a, account["id"], CSV_BYTES, "text/csv", "umsaetze.csv"), 201)
    assert from_csv["status"] == "imported" and from_csv["balance_source"] == "none"
    declared = ok(
        client_a.post(
            f"/api/imports/{from_csv['id']}/balances", json={"closing_balance": "-3028.51"}
        )
    )
    assert declared["status"] == "reconciled"

    from_camt = ok(_upload(client_a, account["id"]), 201)
    refused = ok(
        client_a.post(f"/api/imports/{from_camt['id']}/balances", json={"closing_balance": "0.00"}),
        422,
    )
    assert refused["code"] == "statement.balance_from_file"

    pairs = ok(client_a.get("/api/possible-duplicates", params={"status": "open"}))
    assert len(pairs) == 19
    pair = pairs[0]
    assert (
        client_a.post(f"/api/possible-duplicates/{pair['id']}", json={"status": "open"}).status_code
        == 422
    )
    merged = ok(client_a.post(f"/api/possible-duplicates/{pair['id']}", json={"status": "merged"}))
    assert merged["status"] == "merged" and merged["decided_at"] is not None
    again = client_a.post(f"/api/possible-duplicates/{pair['id']}", json={"status": "kept_both"})
    assert again.status_code == 409


def test_the_opening_balance_is_taken_from_the_first_import(client_a, client_b):
    """POST /imports/{id}/opening-from-closing: the anchor the first import implies (its
    closing less its lines), offered on the read shape; 422 once it no longer applies, 404 in
    another workspace."""
    account = create(client_a, "/api/accounts", ACCOUNT)
    imported = ok(_upload(client_a, account["id"], CSV_BYTES, "text/csv", "umsaetze.csv"), 201)
    path = f"/api/imports/{imported['id']}"
    ok(client_a.post(f"{path}/balances", json={"closing_balance": "-3000.00"}))
    shown = ok(client_a.get(path))
    assert shown["error_code"] == "statement.unreconciled"
    assert shown["derived_opening_balance"] == "28.51"
    assert shown["derived_opening_balance_on"] == "2026-03-31"
    assert client_b.post(f"{path}/opening-from-closing").status_code == 404
    taken = ok(client_a.post(f"{path}/opening-from-closing"))
    assert taken["status"] == "reconciled" and taken["derived_opening_balance"] is None
    assert ok(client_a.get(f"/api/accounts/{account['id']}"))["opening_balance"] == "28.51"
    refused = ok(client_a.post(f"{path}/opening-from-closing"), 422)
    assert refused["code"] == "statement.opening_not_derivable"


def test_another_workspace_gets_404_and_empty_lists(client_a, client_b):
    account = create(client_a, "/api/accounts", ACCOUNT)
    imported = ok(_upload(client_a, account["id"]), 201)
    assert client_b.get(f"/api/accounts/{account['id']}").status_code == 404
    assert client_b.get(f"/api/accounts/{account['id']}/imports").status_code == 404
    assert client_b.get(f"/api/accounts/{account['id']}/transactions").status_code == 404
    assert client_b.get(f"/api/imports/{imported['id']}").status_code == 404
    assert _upload(client_b, account["id"]).status_code == 404
    assert ok(client_b.get("/api/accounts")) == []
    assert ok(client_b.get("/api/possible-duplicates")) == []


# The anonymised export with its Auftragskonto column blank: a bank file naming no account
# of its own, which routing by IBAN (D164) cannot refuse anywhere.
CSV_NO_IBAN = CSV_BYTES.replace(f'"{SAMPLE_IBAN}";'.encode(), b'"";')


@pytest.mark.parametrize(
    "kind_fields",
    [
        {"kind": "wallet", "provider": "Testwallet"},
        {"kind": "exchange", "provider": "BISON"},
    ],
    ids=["wallet", "exchange"],
)
def test_a_wallet_or_an_exchange_takes_no_bank_statement(client_a, dbname, kind_fields):
    """Review of PR #374: a wallet is read from its chains and an exchange from its own export,
    so a bank file is refused there before anything is written (it booked 22 lines and a
    Kontostand card before); the same file still imports onto a bank account."""
    assert CSV_NO_IBAN != CSV_BYTES
    body = {k: v for k, v in ACCOUNT.items() if k != "iban"} | {"label": "Ziel"} | kind_fields
    target = create(client_a, "/api/accounts", body)
    response = _upload(client_a, target["id"], CSV_NO_IBAN, "text/csv", "umsaetze.csv")
    assert ok(response, 422)["code"] == "statement.account_mismatch"
    assert ok(client_a.get(f"/api/accounts/{target['id']}/imports")) == []
    assert ok(client_a.get("/api/inbox")) == []
    with _admin(dbname) as conn:
        written = conn.execute(
            "SELECT (SELECT count(*) FROM transaction WHERE account_id = %(a)s),"
            " (SELECT count(*) FROM statement_import WHERE account_id = %(a)s),"
            " (SELECT count(*) FROM document WHERE workspace_id = %(w)s)",
            {"a": target["id"], "w": target["workspace_id"]},
        ).fetchone()
    assert written == (0, 0, 0)

    bank = create(client_a, "/api/accounts", ACCOUNT)
    imported = ok(_upload(client_a, bank["id"], CSV_NO_IBAN, "text/csv", "umsaetze.csv"), 201)
    assert imported["lines_new"] == 22


def test_a_statement_upload_gets_the_upload_limit_not_the_json_limit(client_a):
    """A year of daily reports or a PDF is over the 1 MiB JSON limit: the imports path must
    reach the route (which then judges the file), not be refused at the transport."""
    account = create(client_a, "/api/accounts", ACCOUNT)
    big = b"PK\x03\x04" + b"\0" * (2 * 1024 * 1024)
    response = _upload(client_a, account["id"], data=big)
    assert response.status_code != 413, response.text
    assert response.status_code == 422


# --- Phase 6 step 1: kind, purpose, provider and the owner shares (D156, D157) -------------


def _owners(client):
    a = create(client, "/api/owners", {"full_name": "Owner A"})
    b = create(client, "/api/owners", {"full_name": "Owner B"})
    return a["id"], b["id"]


def _shares(account):
    return [
        (s["owner_id"], s["share_numerator"], s["share_denominator"]) for s in account["ownership"]
    ]


def _events(client, account_id, type_):
    events = ok(client.get("/api/events", params={"entity_id": account_id}))
    return [e for e in events if e["type"] == type_]


def test_a_patch_sets_kind_purpose_and_provider_as_one_event(client_a):
    account = create(client_a, "/api/accounts", ACCOUNT | {"purpose": "private"})
    url = f"/api/accounts/{account['id']}"
    body = {"kind": "bank_savings", "provider": "Beispielbank", "label": "Tagesgeld"}
    patched = ok(client_a.patch(url, json=body))
    assert (patched["kind"], patched["purpose"], patched["provider"], patched["label"]) == (
        "bank_savings",
        "private",
        "Beispielbank",
        "Tagesgeld",
    )
    (kind_set,) = _events(client_a, account["id"], "account.kind_set")
    assert kind_set["payload"] == {
        "kind": "bank_savings",
        "purpose": "private",
        "provider": "Beispielbank",
    }
    (updated,) = _events(client_a, account["id"], "account.updated")
    assert set(updated["payload"]["changes"]) == {"label"}
    # The same values again change nothing and record nothing.
    assert ok(client_a.patch(url, json={"kind": "bank_savings"})) == patched
    assert len(_events(client_a, account["id"], "account.kind_set")) == 1
    # A bank account stays a bank account: its IBAN is its identity (D156).
    refused = ok(client_a.patch(url, json={"kind": "depot"}), 422)
    assert refused["code"] == "account.kind_not_available"
    assert ok(client_a.patch(url, json={"provider": None}))["provider"] is None


@pytest.fixture
def user_a(auth_a, dbname):
    """client_a's user as a real app_user, so a confirmation's confirmed_by (FK) holds."""
    with _admin(dbname) as conn:
        conn.execute(
            "INSERT INTO app_user (id, workspace_id, email, display_name)"
            " VALUES (%s, %s, %s, 'Test')",
            (auth_a.user_id, auth_a.workspace_id, f"{auth_a.user_id}@example.test"),
        )


def test_a_purpose_change_must_fit_the_bookings(client_a, user_a):
    """D159 for a change of purpose: the rental account holding a rental booking cannot
    become private; once the booking is a code both purposes allow, it can, and back."""
    account = create(client_a, "/api/accounts", ACCOUNT)
    ok(_upload(client_a, account["id"]), 201)
    line = next(
        t
        for t in ok(client_a.get(f"/api/accounts/{account['id']}/transactions"))
        if t["amount"].startswith("-")
    )
    url = f"/api/transactions/{line['id']}/allocations"

    def book(category):
        body = {
            "allocation_set": {
                "transaction_id": line["id"],
                "allocations": [{"amount": line["amount"], "category": category}],
                "method": "user",
                "confidence": "1.000",
            },
            "learn_rule": False,
        }
        ok(client_a.put(url, json=body))

    book("other_expense")
    refused = ok(client_a.patch(f"/api/accounts/{account['id']}", json={"purpose": "private"}), 422)
    assert refused["code"] == "allocation.category_not_for_account"
    assert ok(client_a.get(f"/api/accounts/{account['id']}"))["purpose"] == "rental"

    book("bank_fees")  # the correction supersedes the rental code
    private = ok(client_a.patch(f"/api/accounts/{account['id']}", json={"purpose": "private"}))
    assert private["purpose"] == "private"
    assert (
        ok(client_a.patch(f"/api/accounts/{account['id']}", json={"purpose": "rental"}))["purpose"]
        == "rental"
    )


def test_owner_shares_are_set_superseded_and_listed(client_a):
    a, b = _owners(client_a)
    account = create(client_a, "/api/accounts", ACCOUNT | {"purpose": "private"})
    assert (account["ownership"], account["ownership_missing"]) == ([], True)
    url = f"/api/accounts/{account['id']}/ownership"
    assert ok(client_a.get(url)) == []

    half = {"share_numerator": 1, "share_denominator": 2}
    body = {
        "shares": [
            {"owner_id": a, **half, "reason": "Gemeinschaftskonto"},
            {"owner_id": b, **half, "reason": "Gemeinschaftskonto"},
        ],
        "effective_from": "2026-01-01",
    }
    joint = ok(client_a.post(url, json=body))
    assert joint["ownership_missing"] is False
    assert set(_shares(joint)) == {(a, 1, 2), (b, 1, 2)}
    first = ok(client_a.get(url))
    assert {r["effective_from"] for r in first} == {"2026-01-01"}
    # The same set again is a no-op: no rows, no event.
    assert ok(client_a.post(url, json=body)) == joint
    assert len(_events(client_a, account["id"], "account.ownership_set")) == 1

    sole = ok(
        client_a.post(
            url,
            json={"shares": [{"owner_id": a, "share_numerator": 2, "share_denominator": 2}]},
        )
    )
    assert _shares(sole) == [(a, 1, 1)]  # 2/2 is stored reduced
    (current,) = ok(client_a.get(url))
    assert current["id"] not in {r["id"] for r in first}
    events = _events(client_a, account["id"], "account.ownership_set")
    assert len(events) == 2
    assert sorted(len(e["payload"]["superseded"]) for e in events) == [0, 2]
    assert "Gemeinschaftskonto" not in str([e["payload"] for e in events])
    listed = next(x for x in ok(client_a.get("/api/accounts")) if x["id"] == account["id"])
    assert listed["ownership"] == sole["ownership"]


@pytest.mark.parametrize(
    ("shares", "code"),
    [
        ([("a", 1, 2), ("b", 49, 100)], "ownership.sum_not_one"),
        ([("a", 1, 2), ("a", 1, 2)], "ownership.sum_not_one"),
        ([("a", 1, 2), ("x", 1, 2)], "ownership.owner_missing"),
    ],
)
def test_a_set_that_is_not_whole_is_refused(client_a, shares, code):
    a, b = _owners(client_a)
    ids = {"a": a, "b": b, "x": "00000000-0000-4000-8000-0000000000ff"}
    account = create(client_a, "/api/accounts", ACCOUNT)
    body = {
        "shares": [
            {"owner_id": ids[o], "share_numerator": n, "share_denominator": d} for o, n, d in shares
        ]
    }
    response = client_a.post(f"/api/accounts/{account['id']}/ownership", json=body)
    assert response.status_code == 422
    assert code in response.text
    assert ok(client_a.get(f"/api/accounts/{account['id']}"))["ownership_missing"] is True


def test_another_workspace_cannot_read_or_set_the_shares(client_a, client_b):
    a, _ = _owners(client_a)
    account = create(client_a, "/api/accounts", ACCOUNT)
    url = f"/api/accounts/{account['id']}/ownership"
    body = {"shares": [{"owner_id": a, "share_numerator": 1, "share_denominator": 1}]}
    assert client_b.get(url).status_code == 404
    assert client_b.post(url, json=body).status_code == 404
    assert ok(client_a.get(url)) == []


def test_forgetting_a_learned_iban_needs_one(client_a, client_b):
    """Phase 10 §7.42 (D593): an account whose IBAN no transfer tick taught has nothing to
    forget (409), shows iban_learned false, and another workspace gets 404."""
    account = create(client_a, "/api/accounts", ACCOUNT)
    assert account["iban_learned"] is False
    forget = f"/api/accounts/{account['id']}/learned-iban/forget"
    assert client_a.post(forget).status_code == 409
    assert client_b.post(forget).status_code == 404
    # §7.47 9 (D642) and 2 (D635): nothing to keep, no extra IBAN to forget
    assert account["extra_ibans"] == []
    keep = f"/api/accounts/{account['id']}/learned-iban/keep"
    assert client_a.post(keep).status_code == 409
    assert client_b.post(keep).status_code == 404
    extra = f"/api/accounts/{account['id']}/extra-ibans/{account['id']}/forget"
    assert client_a.post(extra).status_code == 404
    assert client_b.post(extra).status_code == 404


def test_paid_out_from_depot_needs_a_depot_and_a_line(client_a, client_b):
    """Phase 10 §7.48 (D646): „Aus eigenem Depot ausgezahlt“ answers 404 for an unknown line
    or another workspace's depot, 409 for an account that is no depot."""
    depot = create(client_a, "/api/accounts", {**ACCOUNT, "iban": None, "kind": "depot"})
    current = create(client_a, "/api/accounts", ACCOUNT)
    unknown = "00000000-0000-4000-8000-000000000001"
    url = f"/api/transactions/{unknown}/paid-out-from-depot"
    assert client_a.post(url, json={"account_id": depot["id"]}).status_code == 404
    assert client_a.post(url, json={"account_id": current["id"]}).status_code == 409
    assert client_b.post(url, json={"account_id": depot["id"]}).status_code == 404


def test_a_depot_given_its_provider_takes_the_providers_extra_iban(client_a, dbname):
    """Phase 10 §7.49 (D647): POST and PATCH take a depot's provider; a PATCH naming a provider
    whose other depot holds an extra IBAN gives the depot that IBAN too (one account.iban_added),
    read back through GET /accounts/{id}; the same PATCH again adds nothing."""
    body = {**ACCOUNT, "iban": None, "kind": "depot"}
    nord = create(client_a, "/api/accounts", body | {"label": "Nord", "provider": "Quirion"})
    assert nord["provider"] == "Quirion"
    west = create(client_a, "/api/accounts", body | {"label": "West"})
    assert west["provider"] is None
    with _admin(dbname) as conn:  # the IBAN a payout's tick taught the provider's depot
        conn.execute(
            "INSERT INTO account_extra_iban (workspace_id, account_id, iban_masked, iban_hmac)"
            " VALUES (%s, %s, 'DE00 **** 4711', %s)",
            (nord["workspace_id"], nord["id"], bytes(range(32))),
        )
    url = f"/api/accounts/{west['id']}"
    assert ok(client_a.patch(url, json={"provider": "quirion "}))["provider"] == "quirion "
    held = ok(client_a.get(url))["extra_ibans"]
    assert [x["iban_masked"] for x in held] == ["DE00 **** 4711"]
    assert len(_events(client_a, west["id"], "account.iban_added")) == 1
    (kind_set,) = _events(client_a, west["id"], "account.kind_set")
    assert kind_set["payload"]["provider"] == "quirion "
    ok(client_a.patch(url, json={"provider": "quirion "}))
    assert len(_events(client_a, west["id"], "account.iban_added")) == 1
