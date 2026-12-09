"""The routes of phase 10 §7.41 (a) (D575–D578): POST and DELETE /tenants/{id}/ibans, GET
/loans/{id}/paying-account and PATCH /loans/{id} with paying_account_id. Invented values."""

import pytest
from api_support import (
    BAD_CHECKSUM_IBAN,
    GOOD_IBAN,
    create,
    loan_body,
    new_property,
    new_tenant,
    ok,
)

pytestmark = pytest.mark.db

SECOND_IBAN = "AT61 1904 3002 3457 3201"
ACCOUNT = {
    "label": "Mietkonto",
    "bank": "Sparkasse",
    "iban": "DE50100000000000000001",
    "opening_balance": "0.00",
    "opening_balance_on": "2026-03-31",
}


def test_a_tenant_keeps_a_list_of_ibans(client_a, client_b):
    tenant = new_tenant(client_a, iban=GOOD_IBAN)
    path = f"/api/tenants/{tenant['id']}/ibans"

    both = ok(client_a.post(path, json={"iban": SECOND_IBAN}))
    assert [i["iban_masked"] for i in both["ibans"]] == ["DE89 **** 3000", "AT61 **** 3201"]
    assert both["iban_masked"] == "AT61 **** 3201" and "iban" not in both
    assert ok(client_a.get("/api/tenants"))[0]["ibans"] == both["ibans"]

    refused = client_a.post(path, json={"iban": BAD_CHECKSUM_IBAN})
    assert (refused.status_code, refused.json()["code"]) == (422, "iban.bad_checksum")
    assert BAD_CHECKSUM_IBAN not in refused.text

    first = both["ibans"][0]["id"]
    assert client_b.delete(f"{path}/{first}").status_code == 404
    left = ok(client_a.delete(f"{path}/{first}"))
    assert [i["iban_masked"] for i in left["ibans"]] == ["AT61 **** 3201"]
    assert client_a.delete(f"{path}/{first}").status_code == 404
    assert client_b.post(path, json={"iban": SECOND_IBAN}).status_code == 404


def test_the_loans_paying_account_is_read_and_chosen(client_a, client_b):
    pid = new_property(client_a)["id"]
    loan = create(client_a, "/api/loans", loan_body(pid))
    account = create(client_a, "/api/accounts", ACCOUNT)
    path = f"/api/loans/{loan['id']}/paying-account"

    assert ok(client_a.get(path)) == {"account_id": None, "label": None, "proposal": None}
    chosen = ok(
        client_a.patch(f"/api/loans/{loan['id']}", json={"paying_account_id": account["id"]})
    )
    assert chosen["paying_account_id"] == account["id"]
    assert ok(client_a.get(path)) == {
        "account_id": account["id"],
        "label": "Mietkonto",
        "proposal": None,
    }
    assert client_b.get(path).status_code == 404
    other = create(client_b, "/api/accounts", ACCOUNT)
    refused = client_a.patch(f"/api/loans/{loan['id']}", json={"paying_account_id": other["id"]})
    assert refused.status_code == 404
    cleared = ok(client_a.patch(f"/api/loans/{loan['id']}", json={"paying_account_id": None}))
    assert cleared["paying_account_id"] is None
