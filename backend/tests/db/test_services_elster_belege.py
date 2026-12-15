"""Phase 12 step 4 (§11, §12, D698, Q-O417 (b)): services.elster_belege with the fake runner.
The permission for the holder's own data and for the other owner (by Mein ELSTER or the
letter's code), the fetch stored as originals, the comparison's cases, taking a value over and
keeping one's own, and what never leaves: the PIN, the code, an identification number.
Invented names and numbers only (the identification numbers are households.py's synthetic
ones)."""

import json
import logging
import time
from datetime import date

import pytest
from db.test_services_elster import PIN, SETTINGS, TODAY, Box
from pydantic import SecretStr
from sqlalchemy import select

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import elster_beleg as beleg_table
from hausbuch.db.tables import elster_beleg_decision as decision_table
from hausbuch.db.tables import elster_permission as permission_table
from hausbuch.db.tables import elster_transmission as transmission_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import filer_identity as identity_table
from hausbuch.elster import brm, fake, households
from hausbuch.elster.process import RunResult
from hausbuch.schemas.elster import ElsterCheckInputs
from hausbuch.services import elster, elster_belege
from hausbuch.services.elster_build import build_inputs
from hausbuch.services.return_inputs import list_return_inputs

IDNR_A = households.TEST_NUMBERS["{IDNR_A}"]
IDNR_B = households.TEST_NUMBERS["{IDNR_B}"]
CODE = "QWER-TZUI-OPAS"
EMAIL = "abrufer@example.invalid"
HID = "40404"


def lstb(idnr: str, *, employer="Beispiel Werke GmbH", income_tax="7412.00", gross="52000.00"):
    return f"""<VaSt_LStB xmlns="http://finkonsens.de/elster/elstervast/vastlstb/v202601"
 version="202601"><ArbGName>{employer}</ArbGName><Allgemein><IdNr>{idnr}</IdNr></Allgemein>
 <Zeitraum><Von>01.01.2026</Von><Bis>31.12.2026</Bis></Zeitraum>
 <Besteuerungsmerkmal><ELStAM><GueltigAb>0101</GueltigAb><Steuerklasse><Klasse>4</Klasse>
 </Steuerklasse></ELStAM></Besteuerungsmerkmal>
 <Besteuerungsgrund><BruttoArbLohn>{gross}</BruttoArbLohn><LSteuer>{income_tax}</LSteuer>
 <ArbnAnteilRenVers>4836.00</ArbnAnteilRenVers></Besteuerungsgrund></VaSt_LStB>""".encode()


def lersl(idnr: str, amount="8400.00"):
    return f"""<VaSt_LErsL version="202601"><Zuflussjahr>2026</Zuflussjahr>
 <LeistungsEmpfaenger><IdNr>{idnr}</IdNr></LeistungsEmpfaenger>
 <Leistung><Betrag>{amount}</Betrag><Art>Elterngeld</Art></Leistung></VaSt_LErsL>""".encode()


def pers1(idnr: str):
    return f"""<VaSt_Pers1 version="4"><Inhaber><NatPers><QuellHinweis>01</QuellHinweis>
 <Vorname>Ada</Vorname><Name>Muster</Name><GebDat>19880412</GebDat>
 <SteuerIDs><PersIdNr>{idnr}</PersIdNr></SteuerIDs><AdrKette><StrAdr><Str>Beispielweg</Str>
 <HausNr>7</HausNr><Plz>12345</Plz><Ort>Musterstadt</Ort></StrAdr></AdrKette>
 <BankKonto><IBAN>DE00123456780000000000</IBAN></BankKonto></NatPers></Inhaber></VaSt_Pers1>
""".encode()


def rie(idnr: str):
    return f"""<VaSt_RIE version="202601"><BetroffenerFall><Meldejahr>2026</Meldejahr>
 <NatPerson><IdNr>{idnr}</IdNr></NatPerson></BetroffenerFall>
 <Versicherung><Name>Vorsorge AG</Name></Versicherung>
 <Vertragsdaten><BeitragsDaten><Betrag>175.00</Betrag></BeitragsDaten></Vertragsdaten>
</VaSt_RIE>""".encode()


class BelegeRunner(fake.FakeRunner):
    """The fake runner; `script[kind]` answers the next call of that kind (the PIN check and
    every other call get the fake's own answer, a fetch the certificates in `belege`)."""

    def __init__(self) -> None:
        super().__init__()
        self.by_kind: dict[str, list[RunResult]] = {}

    def __call__(self, request, **kwargs):
        snapshot = dict(request)  # the service blanks the PIN and the XML after the call
        queue = self.by_kind.get(request.get("kind"), [])
        if queue:
            self.requests.append(snapshot)
            return queue.pop(0)
        result = super().__call__(request, **kwargs)
        self.requests[-1] = snapshot
        return result


class Belege(Box):
    def __init__(self, engine, ws, store, monkeypatch) -> None:
        super().__init__(engine, ws, store, monkeypatch)
        self.runner = BelegeRunner()
        monkeypatch.setattr(elster, "RUN", self.runner)
        monkeypatch.setattr(elster_belege, "HERSTELLER_ID", lambda conn, settings: HID)
        self.identity(self.a.id, IDNR_A, "1988-04-12")
        self.identity(self.b.id, IDNR_B, "1987-09-03")

    def identity(self, owner_id, idnr, birth):
        self.cmd(
            elster.put_identity,
            "owner",
            owner_id,
            {"idnr": idnr, "birth_date": birth, "last_name": "Muster"},
            settings=SETTINGS,
        )

    def call(self, purpose, owner_id, *, test=True, pin=PIN, code=None, email=EMAIL, year=2026):
        return elster_belege.call(
            self.session,
            SETTINGS,
            self.store,
            year,
            purpose,
            owner_id,
            SecretStr(pin),
            test=test,
            today=TODAY,
            code=SecretStr(code) if code else None,
            test_email=email,
        )

    def view(self, year=2026):
        return self.query(elster_belege.belege_view, SETTINGS, self.store, year)

    def decide(self, beleg_id, decision, **kwargs):
        return self.cmd(
            elster_belege.decide, SETTINGS, self.store, 2026, beleg_id, decision, **kwargs
        )

    def table(self, table):
        return self.query(lambda c: c.execute(select(table)).all())

    def own_permission(self, owner_id=None):
        """A's certificate and the Teilnahme for A's own data (approved at once)."""
        self.certificate(owner_id or self.a.id)
        return self.call("permission", owner_id or self.a.id)


@pytest.fixture
def box(app_engine, fresh_workspaces, blob_store, monkeypatch) -> Belege:
    return Belege(app_engine, fresh_workspaces[0], blob_store, monkeypatch)


def _refused(expected, call, /, *args, **kwargs):
    with pytest.raises(elster.ElsterRefusedError) as err:
        call(*args, **kwargs)
    assert err.value.code == expected, err.value.codes


def _items(view, **match):
    return [i for i in view.items if all(getattr(i, k) == v for k, v in match.items())]


# --- Permissions ---------------------------------------------------------------------------


def test_the_holders_own_data_are_approved_at_once(box):
    result = box.own_permission()
    assert result.outcome == "ok"
    assert (result.permission.status, result.permission.route) == ("genehmigt", "own")
    request = box.runner.requests[-1]
    assert request["kind"] == "permission" and request["data_type_version"] == "SpezRechtTeilnahme"
    assert f"<Testmerker>{brm.TEST_MARK}</Testmerker>" in request["xml"]
    rows = box.rows()
    assert [(r.purpose, r.phase, r.owner_id, r.data_owner_id) for r in rows] == [
        ("permission", "started", box.a.id, box.a.id),
        ("permission", "finished", box.a.id, box.a.id),
    ]
    _refused(elster_belege.PERMISSION_EXISTS, box.call, "permission", box.a.id)


def test_the_other_owner_applies_and_unlocks_with_the_letters_code(box, caplog):
    caplog.set_level(logging.DEBUG)
    box.certificate(box.a.id)
    # a test application gets its code by e-mail: the address is needed then
    _refused(elster_belege.TEST_EMAIL_NEEDED, box.call, "permission", box.b.id, email=None)
    _refused(elster_belege.PERMISSION_MISSING, box.call, "fetch", box.b.id)
    _refused(elster_belege.NO_OPEN_APPLICATION, box.call, "unlock", box.b.id, code=CODE)
    before = len(box.runner.requests)
    result = box.call("permission", box.b.id)
    sent = box.runner.requests[before:]
    antrag = next(r for r in sent if r["kind"] == "permission")
    assert antrag["data_type_version"] == "SpezRechtAntrag"
    assert f"<DateninhaberIdNr>{IDNR_B}</DateninhaberIdNr>" in antrag["xml"]
    assert f"<DatenabruferMail>{EMAIL}</DatenabruferMail>" in antrag["xml"]
    assert f"<Testmerker>{brm.TEST_MARK}</Testmerker>" in antrag["xml"] and not antrag["live"]
    assert result.permission.status == "offen" and result.permission.route is None
    assert result.permission.fetcher_owner_id == box.a.id
    # one application at a time
    _refused(elster_belege.PERMISSION_EXISTS, box.call, "permission", box.b.id)

    result = box.call("unlock", box.b.id, code=CODE)
    assert result.outcome == "ok" and result.permission.status == "genehmigt"
    assert result.permission.antrag_id == box.view().permissions[0].antrag_id

    # neither the code, the PIN nor a number is kept or logged
    stored = json.dumps(
        [dict(r._mapping) for r in box.rows()]
        + [dict(r._mapping) for r in box.table(permission_table)]
        + [dict(r._mapping) for r in box.table(event_table)],
        default=str,
    )
    for secret in (CODE, PIN, IDNR_B, EMAIL):
        assert secret not in stored, secret
        assert secret not in caplog.text, secret
        assert secret not in result.model_dump_json(), secret


def test_the_list_tells_how_she_approves_and_when(box):
    box.certificate(box.a.id)
    box.call("permission", box.b.id)
    antrag_id = box.view().permissions[0].antrag_id
    listed = {
        "antrag_id": antrag_id, "status": "offen", "approve_by": "2027-03-31",
        "valid_until": "9999-12-31", "procedure": "STANDARDVERFAHREN", "idnr": IDNR_B,
        "right": "AbrufEBelege", "role": "fetcher",
    }  # fmt: skip
    ok = {"ok": True, "code": 0, "stage": "process", "eric_version": "45.2.6.0"}
    box.runner.by_kind["permission_list"] = [
        RunResult(answer={**ok, "permissions": [listed]}, error=None, seconds=0.1, peak_mb=None),
        RunResult(
            answer={**ok, "permissions": [listed | {"status": "genehmigt", "procedure": None}]},
            error=None,
            seconds=0.1,
            peak_mb=None,
        ),
    ]
    first = box.call("permission_list", box.b.id)
    assert (first.permission.status, first.permission.route) == ("offen", "mein_elster")
    assert first.permission.approve_by == date(2027, 3, 31)
    second = box.call("permission_list", box.b.id)
    assert (second.permission.status, second.permission.route) == ("genehmigt", "mein_elster")
    list_rows = [r for r in box.rows() if r.purpose == "permission_list"]
    assert all(r.data_owner_id is None for r in list_rows)


def test_an_unknown_permission_is_settled_by_the_list(box):
    box.certificate(box.a.id)
    box.runner.by_kind["permission"] = [
        RunResult(answer=None, error="elster.timeout", seconds=180.0, peak_mb=None)
    ]
    result = box.call("permission", box.b.id)
    assert result.outcome == "unknown" and result.permission is None
    _refused(elster_belege.PERMISSION_UNSETTLED, box.call, "permission", box.b.id)
    _refused(elster_belege.PERMISSION_UNSETTLED, box.call, "unlock", box.b.id, code=CODE)
    # the list reads ELSTER's state: the application arrived
    box.runner.by_kind["permission_list"] = [
        RunResult(
            answer={
                "ok": True, "code": 0, "stage": "process",
                "permissions": [{"antrag_id": "abc123", "status": "offen", "idnr": IDNR_B,
                                 "procedure": "ERSATZVERFAHREN", "role": "fetcher"}],
            },
            error=None, seconds=0.1, peak_mb=None,
        )
    ]  # fmt: skip
    listed = box.call("permission_list", box.b.id)
    assert (listed.permission.status, listed.permission.route) == ("offen", "letter")
    assert box.call("unlock", box.b.id, code=CODE).permission.status == "genehmigt"


def test_a_wrong_pin_and_a_certificate_without_an_idnr_write_nothing(box):
    box.certificate(box.a.id)
    _refused(elster.PIN_WRONG, box.call, "permission", box.a.id, pin="wrong-0815")
    assert box.rows() == []
    box.cmd(elster.delete_certificate, box.a.id)
    data = fake.certificate(PIN, id_kind="Steuernummer")
    checked = elster.check_certificate(data, PIN, today=TODAY)
    box.cmd(elster.store_certificate, box.a.id, data, checked, settings=SETTINGS)
    _refused(elster_belege.CERTIFICATE_NOT_IDNR, box.call, "permission", box.a.id)
    assert box.rows() == []


# --- Fetching and comparing ----------------------------------------------------------------


def test_a_fetch_stores_originals_and_proposes_then_confirms(box):
    box.own_permission()
    box.runner.belege = [("VaSt_LStB", lstb(IDNR_A)), ("VaSt_XYZ", b"<VaSt_XYZ/>")]
    _refused(elster_belege.YEAR_OUT_OF_RANGE, box.call, "fetch", box.a.id, year=2021)
    started = time.perf_counter()
    result = box.call("fetch", box.a.id)
    print(f"fetch with two certificates: {(time.perf_counter() - started) * 1000:.0f} ms")
    assert (result.outcome, result.fetched) == ("ok", 2)
    view = result.view
    assert {b.beleg_type for b in view.belege} == {"VaSt_LStB", "VaSt_XYZ"}
    (proposed,) = _items(view, kind="wage")
    assert proposed.outcome == "proposed" and proposed.owner == str(box.a.id)
    assert proposed.values["income_tax"] == "7412.00"
    assert [i.outcome for i in _items(view, kind="unparsed")] == ["kept_unparsed"]
    rows = box.table(beleg_table)
    assert IDNR_A not in json.dumps([r.fields for r in rows])
    wage_beleg = next(b for b in view.belege if b.beleg_type == "VaSt_LStB")

    started = time.perf_counter()
    box.decide(wage_beleg.id, "take_over")
    print(f"take over: {(time.perf_counter() - started) * 1000:.0f} ms")
    (row,) = box.query(list_return_inputs, tax_year=2026)
    assert row.document_id == wage_beleg.document_id and row.value.income_tax == 7412
    assert row.value.tax_class == 4
    started = time.perf_counter()
    view = box.view()
    print(f"GET belege: {(time.perf_counter() - started) * 1000:.0f} ms")
    (confirmed,) = _items(view, kind="wage")
    assert confirmed.outcome == "confirmed" and confirmed.app_ids == [str(row.id)]
    (decision,) = box.table(decision_table)
    assert (decision.decision, decision.return_input_id) == ("take_over", row.id)


def test_a_difference_kept_is_sent_and_warned_and_take_over_supersedes(box):
    box.own_permission()
    box.runner.belege = [("VaSt_LStB", lstb(IDNR_A))]
    box.call("fetch", box.a.id)
    first = box.view().belege[0]
    box.decide(first.id, "take_over")
    (mine,) = box.query(list_return_inputs, tax_year=2026)
    # the employer corrects its certificate: ELSTER now says otherwise
    box.runner.belege = [("VaSt_LStB", lstb(IDNR_A, income_tax="7421.00"))]
    box.call("fetch", box.a.id)
    view = box.view()
    (item,) = _items(view, kind="wage")
    assert item.outcome == "differs" and not item.kept
    assert [(d.field, d.app, d.elster) for d in item.differences] == [
        ("income_tax", "7412.00", "7421.00")
    ]
    beleg = view.belege[0]
    _refused(elster_belege.DECISION_NOT_APPLICABLE, box.decide, beleg.id, "identity")
    box.decide(beleg.id, "keep", return_input_id=mine.id)
    (item,) = _items(box.view(), kind="wage")
    assert item.kept
    persons = {box.a.id: "A", box.b.id: "B"}
    kept = box.query(elster_belege.kept_edaten, 2026, persons)
    assert {(k.person, k.key) for k in kept} == {
        ("A", "pay.income_tax"),
        ("A", "pay.income_tax_class_6"),
    }
    # the same certificate fetched again keeps the decision (named by its original)
    box.call("fetch", box.a.id)
    assert _items(box.view(), kind="wage")[0].kept

    box.decide(box.view().belege[0].id, "take_over")
    rows = box.query(list_return_inputs, tax_year=2026)
    assert len(rows) == 1 and rows[0].supersedes_id == mine.id
    assert rows[0].value.income_tax == 7421
    assert _items(box.view(), kind="wage")[0].outcome == "confirmed"
    assert box.query(elster_belege.kept_edaten, 2026, persons) == []
    history = box.query(list_return_inputs, tax_year=2026, include_history=True)
    assert {r.id for r in history} == {mine.id, rows[0].id}  # nothing overwritten


def test_kept_values_reach_the_builder_and_the_check(box):
    box.own_permission()
    box.runner.belege = [("VaSt_LStB", lstb(IDNR_A))]
    box.call("fetch", box.a.id)
    box.decide(box.view().belege[0].id, "take_over")
    (mine,) = box.query(list_return_inputs, tax_year=2026)
    box.runner.belege = [("VaSt_LStB", lstb(IDNR_A, gross="52100.00"))]
    box.call("fetch", box.a.id)
    box.decide(box.view().belege[0].id, "keep")
    started = time.perf_counter()
    inputs = box.query(build_inputs, SETTINGS, 2026, today=TODAY, hersteller_id=HID)
    print(f"build inputs with a kept value: {(time.perf_counter() - started) * 1000:.0f} ms")
    place = next(o.person for o in inputs.owners if o.owner_id == box.a.id)
    assert {(k.person, k.key) for k in inputs.kept_edaten} == {
        (place, "pay.gross"),
        (place, "pay.gross_class_6"),
    }
    from hausbuch.services.elster_check import year_facts

    facts = box.query(year_facts, 2026, inputs, _built(inputs))
    assert facts["beleg_differs_kept"] is True


def _built(inputs):
    from hausbuch.elster import builder
    from hausbuch.rules.tax import registry

    return builder.build(inputs, registry.elster_mapping(2026))


def test_a_benefit_against_the_typed_row_and_the_bookings(box):
    box.certificate(box.b.id)
    box.call("permission", box.b.id)
    box.runner.belege = [("VaSt_LErsL", lersl(IDNR_B))]
    box.call("fetch", box.b.id)
    view = box.view()
    (item,) = _items(view, kind="benefit")
    assert (item.outcome, item.owner, item.values["amount"]) == (
        "proposed",
        str(box.b.id),
        "8400.00",
    )
    beleg = view.belege[0]
    box.decide(beleg.id, "take_over", benefit="elterngeld")
    (row,) = box.query(list_return_inputs, tax_year=2026)
    assert (row.value.benefit, row.value.amount, row.document_id) == (
        "elterngeld", 8400, beleg.document_id,
    )  # fmt: skip
    assert _items(box.view(), kind="benefit")[0].outcome == "confirmed"


def test_master_data_are_proposed_and_taken_into_the_identity(box):
    box.own_permission()
    box.runner.belege = [("VaSt_Pers1", pers1(IDNR_A))]
    box.call("fetch", box.a.id)
    view = box.view()
    (item,) = _items(view, kind="master")
    assert item.outcome == "identity_proposed"
    assert set(item.identity_fields) == {
        "first_name", "street", "house_number", "postcode", "city"
    }  # fmt: skip
    assert "Musterstadt" not in view.model_dump_json() and IDNR_A not in view.model_dump_json()
    assert box.table(beleg_table)[0].fields is None  # the master data stay in the original
    box.decide(view.belege[0].id, "identity")
    identities = box.table(identity_table)
    fetched = [r for r in identities if r.source == "elster_stammdaten"]
    assert {r.subject for r in fetched} == {"owner", "household"}
    assert all(r.document_id == view.belege[0].document_id for r in fetched)
    (item,) = _items(box.view(), kind="master")
    assert item.outcome == "confirmed"


def test_a_riester_certificate_is_the_checks_blocker(box):
    box.own_permission()
    box.runner.belege = [("VaSt_RIE", rie(IDNR_A))]
    box.call("fetch", box.a.id)
    assert box.query(elster_belege.pension_certificates, 2026) == ["riester"]
    (item,) = _items(box.view(), kind="riester")
    assert item.outcome == "shown" and item.values["amount"] == "175.00"


def test_a_failed_or_unknown_fetch_changes_nothing(box):
    box.own_permission()
    box.runner.by_kind["fetch"] = [
        RunResult(answer=None, error="elster.crashed", seconds=1.0, peak_mb=None),
        RunResult(
            answer={"ok": False, "code": 610201106, "stage": "certificate"},
            error="elster.certificate", seconds=1.0, peak_mb=None,
        ),
    ]  # fmt: skip
    assert box.call("fetch", box.a.id).outcome == "unknown"
    assert box.call("fetch", box.a.id).outcome == "failed"
    view = box.view()
    assert view.belege == [] and view.items == [] and view.fetched == {}
    assert box.table(beleg_table) == []


def test_missing_at_elster_only_after_a_fetch(box):
    box.own_permission()
    box.runner.belege = [("VaSt_LStB", lstb(IDNR_A))]
    box.call("fetch", box.a.id)
    box.decide(box.view().belege[0].id, "take_over")
    box.runner.belege = []  # the next fetch: ELSTER lists none any more
    box.call("fetch", box.a.id)
    (note,) = _items(box.view(), kind="wage")
    assert note.outcome == "missing_at_elster"


def test_another_workspace_sees_nothing(box, app_engine, fresh_workspaces):
    box.own_permission()
    box.runner.belege = [("VaSt_LStB", lstb(IDNR_A))]
    box.call("fetch", box.a.id)
    other = fresh_workspaces[1]
    with workspace_transaction(app_engine, other) as conn:
        for table in (beleg_table, permission_table, transmission_table, decision_table):
            assert conn.execute(select(table)).all() == []
        view = elster_belege.belege_view(conn, SETTINGS, box.store, 2026)
        assert view.belege == [] and view.permissions == []


def test_the_check_reads_a_riester_certificate_as_a_yes():
    from rules.test_elster_blockers import CASES, inputs_of

    from hausbuch.rules.tax import registry
    from hausbuch.rules.tax.elster import blockers

    clean = inputs_of(CASES["clean_year_no_blockers"])
    found = blockers.check(
        clean.model_copy(update={"pension_certificates": ["riester"]}), registry.rule_set(2026)
    )
    assert [(i.code, i.waiver_key) for i in found if i.code == "elster.form_planned"] == [
        ("elster.form_planned", "riester")
    ]
    ruerup = blockers.check(
        clean.model_copy(update={"pension_certificates": ["ruerup"]}), registry.rule_set(2026)
    )
    assert [
        (i.code, i.waiver_key, i.params) for i in ruerup if i.code == "elster.form_planned"
    ] == [("elster.form_planned", None, {"key": "ruerup"})]
    assert ElsterCheckInputs.model_fields["pension_certificates"].default_factory() == []


def test_fetched_beleg_original_cannot_be_deleted(box):
    from hausbuch.services import documents

    box.own_permission()
    box.runner.belege = [("VaSt_LStB", lstb(IDNR_A)), ("VaSt_Pers1", pers1(IDNR_A))]
    result = box.call("fetch", box.a.id)
    assert result.outcome == "ok" and result.fetched == 2
    rows = box.view().belege
    assert len(rows) == 2
    for row in rows:
        assert documents.BLOCK_ELSTER_BELEG in box.query(
            documents.deletion_blockers, row.document_id
        )
        with pytest.raises(documents.DocumentInUseError) as err:
            box.cmd(documents.delete_document, row.document_id)
        assert documents.BLOCK_ELSTER_BELEG in err.value.codes


def test_empty_permission_list_settles_unknown_permission(box):
    box.certificate(box.a.id)
    box.runner.by_kind["permission"] = [
        RunResult(answer=None, error="elster.timeout", seconds=180.0, peak_mb=None)
    ]
    assert box.call("permission", box.b.id).outcome == "unknown"
    # a failed list does not settle the unknown call
    box.runner.by_kind["permission_list"] = [
        RunResult(answer=None, error="elster.crashed", seconds=1.0, peak_mb=None),
        RunResult(
            answer={"ok": True, "code": 0, "stage": "process", "permissions": []},
            error=None,
            seconds=0.1,
            peak_mb=None,
        ),
    ]
    assert box.call("permission_list", box.b.id).outcome == "unknown"
    _refused(elster_belege.PERMISSION_UNSETTLED, box.call, "permission", box.b.id)
    # an ok list showing no application settles it: applying again is allowed
    assert box.call("permission_list", box.b.id).outcome == "ok"
    assert box.call("permission", box.b.id).permission.status == "offen"


def test_review_fixes_belege_state_and_validation(box):
    """Regression tests for Phase 12 step 4 review findings 2, 3, 4, 5, 6, 7."""
    # Finding 2: repeated take_over / identity refuse cleanly; repeated keep does not duplicate
    box.own_permission()
    long_street_xml = (
        f'<VaSt_Pers1 version="4"><Inhaber><NatPers><QuellHinweis>01</QuellHinweis>'
        f"<Vorname>Ada</Vorname><Name>Muster</Name><GebDat>19880412</GebDat>"
        f"<SteuerIDs><PersIdNr>{IDNR_A}</PersIdNr></SteuerIDs><AdrKette><StrAdr>"
        f"<Str>Buergermeister-Lange-Strasse-30-Lang</Str><HausNr>7</HausNr>"
        f"<Plz>12345</Plz><Ort>Musterstadt</Ort></StrAdr></AdrKette></NatPers></Inhaber>"
        f"</VaSt_Pers1>"
    ).encode()
    box.runner.belege = [("VaSt_LStB", lstb(IDNR_A)), ("VaSt_Pers1", long_street_xml)]
    res = box.call("fetch", box.a.id)
    assert res.outcome == "ok" and res.fetched == 2
    wage_row = next(b for b in res.view.belege if b.beleg_type == "VaSt_LStB")
    master_row = next(b for b in res.view.belege if b.beleg_type == "VaSt_Pers1")

    # Finding 5: overlong street (>25 chars) is not proposed and does not cause a 422 rollback
    (master_item,) = _items(res.view, kind="master")
    assert "street" not in master_item.identity_fields
    assert "first_name" in master_item.identity_fields and "city" in master_item.identity_fields
    box.decide(master_row.id, "identity")
    _refused(elster_belege.DECISION_NOT_APPLICABLE, box.decide, master_row.id, "identity")

    box.decide(wage_row.id, "take_over")
    _refused(elster_belege.DECISION_NOT_APPLICABLE, box.decide, wage_row.id, "take_over")
    assert len(box.query(list_return_inputs, tax_year=2026)) == 1

    # Finding 4: keeping a social-security-only difference still sets beleg_differs_kept=True
    diff_pension = lstb(IDNR_A).replace(b"4836.00", b"4900.00")
    box.runner.belege = [("VaSt_LStB", diff_pension)]
    box.call("fetch", box.a.id)
    beleg_id = box.view().belege[0].id
    box.decide(beleg_id, "keep")
    before_decisions = len(box.table(decision_table))
    box.decide(beleg_id, "keep")  # idempotent under workspace lock
    assert len(box.table(decision_table)) == before_decisions
    persons = {box.a.id: "A", box.b.id: "B"}
    assert box.query(elster_belege.kept_edaten, 2026, persons) == []
    assert box.query(elster_belege.has_kept_difference, 2026) is True

    # Finding 7: dotted schema_version persists; non-ASCII elster_id falls back cleanly
    box.runner.by_kind["fetch"] = [
        RunResult(
            answer={
                "ok": True,
                "code": 0,
                "stage": "process",
                "eric_version": "45.2.6.0",
                "belege": [
                    {
                        "file": "b1.xml",
                        "id": "äöü123",
                        "type": "VaSt_LStB",
                        "schema_version": "2026.1",
                    }
                ],
                "files": ["b1.xml"],
            },
            files={"b1.xml": lstb(IDNR_A)},
            error=None,
            seconds=0.1,
            peak_mb=None,
        )
    ]
    dotted = box.call("fetch", box.a.id)
    assert dotted.outcome == "ok" and dotted.fetched == 1
    assert dotted.view.belege[0].schema_version == "2026.1"


def test_review_fixes_permission_fetcher_and_test_mark(box):
    """Regression tests for Phase 12 step 4 review findings 3 and 6."""
    # Finding 6: test permission_list must not settle an unknown live permission
    box.certificate(box.a.id)
    box.runner.by_kind["permission"] = [
        RunResult(answer=None, error="elster.timeout", seconds=180.0, peak_mb=None)
    ]
    assert box.call("permission", box.b.id, test=False, email=None).outcome == "unknown"
    box.runner.by_kind["permission_list"] = [
        RunResult(
            answer={"ok": True, "code": 0, "stage": "process", "permissions": []},
            error=None,
            seconds=0.1,
            peak_mb=None,
        ),
        RunResult(
            answer={"ok": True, "code": 0, "stage": "process", "permissions": []},
            error=None,
            seconds=0.1,
            peak_mb=None,
        ),
    ]
    # Test-mode list does NOT settle the live unknown call
    assert box.call("permission_list", box.b.id, test=True).outcome == "ok"
    _refused(
        elster_belege.PERMISSION_UNSETTLED,
        box.call,
        "permission",
        box.b.id,
        test=False,
        email=None,
    )
    # Live-mode list settles it
    assert box.call("permission_list", box.b.id, test=False).outcome == "ok"

    # Finding 3: A's permission for B does not satisfy B's own newly uploaded certificate
    assert box.call("permission", box.b.id).permission.status == "offen"
    assert box.call("unlock", box.b.id, code=CODE).permission.status == "genehmigt"
    # Now B uploads her own personal_idnr certificate -> _fetcher(B) becomes B
    box.certificate(box.b.id)
    _refused(elster_belege.PERMISSION_MISSING, box.call, "fetch", box.b.id)
    own = box.call("permission", box.b.id)
    assert (own.permission.status, own.permission.route, own.permission.fetcher_owner_id) == (
        "genehmigt",
        "own",
        box.b.id,
    )
