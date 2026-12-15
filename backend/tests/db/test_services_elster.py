"""Phase 12 step 3 (§4, §10, D691, D694, D695): services.elster with the fake runner. The year
is a synthetic household (elster/households.yaml) placed on the workspace's two owners, so
each test decides only the state around the send; the workspace's own read is covered by
test_services_elster_build.py and test_the_year_is_read_from_the_workspace below."""

import hashlib
import logging
import time
import uuid
from datetime import date
from types import SimpleNamespace

import fixture_models_phase12 as phase12
import pytest
from rules.test_elster_blockers import CASES as BLOCKER_CASES
from rules.test_elster_blockers import inputs_of
from sqlalchemy import case, insert, select, text

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import app_user
from hausbuch.db.tables import elster_certificate as certificate_table
from hausbuch.db.tables import elster_confirmation as confirmation_table
from hausbuch.db.tables import elster_transmission as transmission_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import filer_identity as identity_table
from hausbuch.elster import builder, fake, households, process, render
from hausbuch.elster.process import RunResult
from hausbuch.rules.errors import RuleError
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.elster import offices
from hausbuch.schemas.enums import ActorType
from hausbuch.schemas.property import OwnerCreate
from hausbuch.services import elster
from hausbuch.services.context import Actor, new_command
from hausbuch.services.elster_build import person_a
from hausbuch.services.errors import RuleViolationError
from hausbuch.services.owners import create_owner

SETTINGS = SimpleNamespace(session_key=bytes(range(1, 33)))
TODAY = date(2027, 3, 1)
PIN = "pin-4711-fixture"
STATE_KEYS = {
    "today",
    "purpose",
    "waivers",
    "live",
    "library_beta",
    "certificate_valid",
    "notices_seen",
    "other_owner_confirmed",
    "already_sent",
    "outcome_unknown",
}
CLEAN_FACTS = {
    k: v
    for k, v in inputs_of(BLOCKER_CASES["clean_year_no_blockers"]).model_dump().items()
    if k not in STATE_KEYS
}
MAPPING = registry.elster_mapping(2026)


class SendScript(fake.FakeRunner):
    """The fake runner; a scripted result answers the next send only (the PIN check before a
    send and every other call get the fake's own answer)."""

    def __call__(self, request, **kwargs):
        if request.get("kind") == "send" and self.script:
            self.requests.append(request)
            return self.script.pop(0)
        script, self.script = self.script, []
        try:
            return super().__call__(request, **kwargs)
        finally:
            self.script = script


class Box:
    """A workspace with two owners and a member, the fake runner and the synthetic year."""

    def __init__(self, engine, ws, store, monkeypatch) -> None:
        self.engine, self.ws, self.store = engine, ws, store
        self.member = uuid.uuid4()
        with workspace_transaction(engine, ws) as conn:
            conn.execute(
                insert(app_user).values(
                    id=self.member,
                    workspace_id=ws,
                    email=f"{self.member}@example.invalid",
                    display_name="A",
                )
            )
        self.actor = Actor(ActorType.USER, f"user:{self.member}")
        self.a = self.cmd(
            create_owner, OwnerCreate(full_name="Person A", church_tax=False, tax_state=None)
        )
        self.b = self.cmd(
            create_owner, OwnerCreate(full_name="Person B", church_tax=False, tax_state=None)
        )
        self.runner = SendScript()
        self.suffix = ""  # a changed fact: the XML (and its hash) differ
        self.household = {}  # the household's identity changed (its office, tax number)
        self.religions = {}  # an owner's religion code changed, by place (A, B)
        monkeypatch.setattr(elster, "RUN", self.runner)
        monkeypatch.setattr(elster, "AVAILABLE", lambda: True)
        monkeypatch.setattr(elster, "INSTALLED", lambda: "45.2.6.0")
        monkeypatch.setattr(elster, "READ_YEAR", self.read_year)
        self.session = elster.Session(engine, ws, self.actor)

    def read_year(self, conn, settings, tax_year, *, today):
        first = person_a(conn)
        ids = {"A": first, "B": self.b.id if first == self.a.id else self.a.id}
        inputs = households.household("joint_two_employees_one_flat", hersteller_id="40404")
        owners = [o.model_copy(update={"owner_id": ids[o.person]}) for o in inputs.owners]
        owners = [
            o.model_copy(
                update={
                    "identity": o.identity.model_copy(update={"religion": self.religions[o.person]})
                }
            )
            if o.person in self.religions
            else o
            for o in owners
        ]
        inputs = inputs.model_copy(update={"owners": owners, "test": False})  # canonical
        if self.household:
            hh = inputs.household
            identity = hh.identity.model_copy(update=self.household)
            state = offices.state_of(identity.tax_office)
            inputs = inputs.model_copy(
                update={"household": hh.model_copy(update={"identity": identity, "state": state})}
            )
        built = builder.build(inputs, MAPPING)
        xml = render.render(built.values, MAPPING) + self.suffix
        return elster.Year(inputs, built, MAPPING, xml, dict(CLEAN_FACTS))

    def cmd(self, command, *args, **kwargs):
        with workspace_transaction(self.engine, self.ws) as conn:
            return command(new_command(conn, self.ws, self.actor), *args, **kwargs)

    def query(self, query, *args, **kwargs):
        with workspace_transaction(self.engine, self.ws) as conn:
            return query(conn, *args, **kwargs)

    def view(self):
        return self.query(elster.return_view, SETTINGS, 2026, today=TODAY, member=self.member)

    def certificate(self, owner_id=None, pin=PIN):
        data = fake.certificate(pin)
        checked = elster.check_certificate(data, pin, today=TODAY)
        return self.cmd(
            elster.store_certificate, owner_id or self.a.id, data, checked, settings=SETTINGS
        )

    def ready(self, *, live=True):
        """Everything a real send needs: the certificate, the notices, the switch, a validated
        preview and both confirmations."""
        self.certificate()
        self.cmd(elster.notices_seen, list(elster.NOTICES))
        self.cmd(elster.set_live, live)
        view = elster.validate(self.session, SETTINGS, self.store, 2026, today=TODAY)
        for role in ("sender", "other_owner"):
            self.cmd(elster.confirm, 2026, view.xml_sha256, role, settings=SETTINGS, today=TODAY)
        return view.xml_sha256

    def send(self, sha, *, test=False, pin=PIN):
        return elster.send(
            self.session,
            SETTINGS,
            self.store,
            2026,
            xml_sha256=sha,
            pin=pin,
            test=test,
            today=TODAY,
        )

    def rows(self):
        t = transmission_table.c
        phase = case((t.phase == "started", 0), (t.phase == "finished", 1), else_=2)
        return self.query(
            lambda c: c.execute(
                select(transmission_table).order_by(t.recorded_at, phase, t.id)
            ).all()
        )


@pytest.fixture
def box(app_engine, fresh_workspaces, blob_store, monkeypatch) -> Box:
    return Box(app_engine, fresh_workspaces[0], blob_store, monkeypatch)


def _refused(code, call, *args, **kwargs):
    with pytest.raises(elster.ElsterRefusedError) as err:
        call(*args, **kwargs)
    assert err.value.code == code, err.value.codes
    return err.value


# --- The certificate -----------------------------------------------------------------------


def test_a_certificate_is_checked_once_and_stored_encrypted(box):
    info = box.certificate()
    assert (info.owner_id, info.valid_until, info.holder_kind) == (
        box.a.id,
        date(2029, 6, 30),
        "personal_idnr",
    )
    (request,) = box.runner.requests
    assert request["kind"] == "cert_check" and request["pin"] == PIN
    row = box.query(lambda c: c.execute(select(certificate_table)).one())
    assert fake.CERT_MARK not in bytes(row.ciphertext)
    assert PIN.encode() not in bytes(row.ciphertext)
    assert box.query(elster.open_certificate, SETTINGS, box.a.id) == fake.certificate(PIN)
    status = box.query(elster.status, SETTINGS, member=box.member, today=TODAY)
    assert [(c.owner_id, c.readable, c.expired) for c in status.certificates] == [
        (box.a.id, True, False)
    ]
    # Q-O433 (a): no choice stored, so A is the owner whose certificate is stored
    assert status.person_a == box.a.id and status.sender_owner_id is None


def test_a_wrong_pin_an_expired_file_and_an_organisation(box):
    with pytest.raises(RuleError) as err:
        elster.check_certificate(fake.certificate(PIN), "wrong", today=TODAY)
    assert err.value.code == elster.PIN_WRONG
    with pytest.raises(RuleError) as err:
        elster.check_certificate(fake.certificate(PIN, valid_until="2027-01-31"), PIN, today=TODAY)
    assert err.value.code == elster.CERTIFICATE_EXPIRED
    org = elster.check_certificate(
        fake.certificate(PIN, registrant="Organisation"), PIN, today=TODAY
    )
    assert org.holder_kind == "organisation"
    assert box.query(lambda c: c.execute(select(certificate_table)).all()) == []


def test_the_certificate_is_bound_to_workspace_and_owner(box):
    """elster_send_state.yaml certificate_bound_to_workspace_and_owner: a ciphertext copied to
    another owner's row does not open."""
    case = {c.name: c for c in phase12.load("elster_send_state").cases}[
        "certificate_bound_to_workspace_and_owner"
    ]
    assert case.certificate == {"stored_for": "A", "moved_to": "B"}
    box.certificate(box.a.id)
    with workspace_transaction(box.engine, box.ws) as conn:
        conn.execute(
            certificate_table.update()
            .where(certificate_table.c.owner_id == box.a.id)
            .values(owner_id=box.b.id)
        )
    assert box.query(elster.open_certificate, SETTINGS, box.b.id) is None
    status = box.query(elster.status, SETTINGS, member=box.member, today=TODAY)
    assert [c.readable for c in status.certificates] == [False]
    assert box.query(elster.unreadable_owner_ids, SETTINGS) == [box.b.id]
    # and under another session key nothing opens either
    box.certificate(box.a.id)
    other = SimpleNamespace(session_key=bytes(range(2, 34)))
    assert box.query(elster.open_certificate, other, box.a.id) is None
    assert case.result == elster.CERTIFICATE_UNREADABLE


def test_a_certificate_is_replaced_and_removed(box):
    first = box.certificate()
    second = box.certificate()
    assert second.uploaded_at >= first.uploaded_at
    assert len(box.query(lambda c: c.execute(select(certificate_table)).all())) == 1
    box.cmd(elster.delete_certificate, box.a.id)
    assert box.query(lambda c: c.execute(select(certificate_table)).all()) == []
    types = box.query(lambda c: c.execute(select(event_table.c.type)).scalars().all())
    assert types.count("elster.certificate_stored") == 2
    assert "elster.certificate_removed" in types


# --- Identity, notices, the switch, Person A ----------------------------------------------


def test_an_identity_is_written_whole_and_read_masked(box):
    idnr = households.TEST_NUMBERS["{IDNR_A}"]
    row = box.cmd(
        elster.put_identity,
        "owner",
        box.a.id,
        {"idnr": idnr, "first_name": "Ada", "last_name": "Muster"},
        settings=SETTINGS,
    )
    assert row.masked == {"idnr": "…" + idnr[-3:], "first_name": "Ada", "last_name": "Muster"}
    newer = box.cmd(
        elster.put_identity,
        "owner",
        box.a.id,
        {"idnr": idnr, "first_name": "Ada"},
        settings=SETTINGS,
    )
    rows = box.query(elster.identities, SETTINGS, "owner")
    assert [r.id for r in rows] == [newer.id] and "last_name" not in newer.masked
    assert idnr not in rows[0].model_dump_json()
    stored = box.query(lambda c: c.execute(select(identity_table)).all())
    assert len(stored) == 2 and all(idnr.encode() not in bytes(r.ciphertext) for r in stored)
    with pytest.raises(RuleViolationError) as err:
        box.cmd(elster.put_identity, "owner", box.a.id, {"idnr": "12345"}, settings=SETTINGS)
    assert "12345" not in str(err.value) and "idnr" in str(err.value)


def test_notices_the_switch_and_person_a(box):
    status = box.query(elster.status, SETTINGS, member=box.member, today=TODAY)
    assert status.notices_seen == [] and not status.live and status.test_send_offered
    box.cmd(elster.notices_seen, ["os_data"])
    box.cmd(elster.notices_seen, ["data_protection", "log_files"])
    box.cmd(elster.set_live, True)
    status = box.query(elster.status, SETTINGS, member=box.member, today=TODAY)
    assert status.notices_seen == list(elster.NOTICES)
    assert status.live and not status.test_send_offered
    # Q-O433 (a): by name A is first; the choice makes B Person A, in the return too
    assert status.person_a == box.a.id
    assert box.cmd(elster.set_sender, box.b.id) == box.b.id
    year = box.query(box.read_year, SETTINGS, 2026, today=TODAY)
    assert [(o.person, o.owner_id) for o in year.inputs.owners] == [
        ("A", box.b.id),
        ("B", box.a.id),
    ]
    assert box.cmd(elster.set_sender, None) == box.a.id


# --- Prüfen, confirm, waive ---------------------------------------------------------------


def test_validate_keeps_the_preview_and_lists_the_fields(box):
    started = time.perf_counter()
    view = elster.validate(box.session, SETTINGS, box.store, 2026, today=TODAY)
    print(f"validate (fake runner): {(time.perf_counter() - started) * 1000:.0f} ms")
    assert view.validation is not None and view.validation.outcome == "ok"
    assert view.validation.preview_pdf
    assert view.xml_sha256 and view.status == "not_filed"
    pdf = box.query(elster.preview_pdf, box.store, 2026, view.xml_sha256)
    assert pdf.startswith(b"%PDF")
    idnr = households.TEST_NUMBERS["{IDNR_A}"]
    assert idnr not in view.model_dump_json() and "40404" not in view.model_dump_json()
    ids = [f for f in view.fields if f.key == "vorsatz.idnr"]
    assert ids and all(f.value.startswith("…") for f in ids)
    assert any(f.sources for f in view.fields)
    (validate_request,) = box.runner.requests
    assert validate_request["kind"] == "validate" and "certificate" not in validate_request
    rows = box.rows()
    assert [(r.purpose, r.phase, r.outcome) for r in rows] == [
        ("validate", "started", None),
        ("validate", "finished", "ok"),
    ]
    # a real send is blocked until the certificate, notices, switch and confirmations are there
    codes = {i.code for i in view.blockers}
    assert {"elster.certificate_missing_or_expired", "elster.notices_unseen"} <= codes
    assert "elster.live_off" in codes and "elster.other_owner_unconfirmed" in codes


def test_confirm_names_the_current_validated_xml(box):
    _refused(
        elster.PREVIEW_STALE,
        box.cmd,
        elster.confirm,
        2026,
        "0" * 64,
        "sender",
        settings=SETTINGS,
        today=TODAY,
    )
    sha = box.query(box.read_year, SETTINGS, 2026, today=TODAY).xml_sha256
    # not validated yet: nothing to confirm
    _refused(
        elster.PREVIEW_STALE,
        box.cmd,
        elster.confirm,
        2026,
        sha,
        "sender",
        settings=SETTINGS,
        today=TODAY,
    )
    sha = box.ready()
    view = box.view()
    assert view.sender_confirmed and view.other_owner_confirmed
    assert {c.role for c in view.confirmations} == {"sender", "other_owner"}
    assert all(c.recorded_by == box.member for c in view.confirmations)


def test_a_waiver_is_recorded_once(box):
    box.cmd(elster.waive, 2026, "riester", settings=SETTINGS, today=TODAY)
    box.cmd(elster.waive, 2026, "riester", settings=SETTINGS, today=TODAY)
    rows = box.query(lambda c: c.execute(select(confirmation_table)).all())
    assert [(r.role, r.waiver_key, r.xml_sha256) for r in rows] == [("waiver", "riester", None)]


# --- Senden --------------------------------------------------------------------------------


def test_a_real_send_goes_through_and_files_the_year(box):
    sha = box.ready()
    started = time.perf_counter()
    result = box.send(sha)
    print(f"send (fake runner): {(time.perf_counter() - started) * 1000:.0f} ms")
    assert result.outcome == "ok" and result.transfer_ticket and not result.test_mark
    assert result.xml_document_id and result.receipt_document_id and result.answer_document_id
    request = box.runner.requests[-1]
    assert request["kind"] == "send" and request["live"] is True
    assert request["pin"] == "" and request["certificate"] == {}  # dropped after the call
    rows = [r for r in box.rows() if r.purpose == "send"]
    assert [(r.phase, r.outcome) for r in rows] == [("started", None), ("finished", "ok")]
    assert all(r.owner_id == box.a.id and r.xml_sha256 == sha for r in rows)
    view = box.view()
    assert view.status == "filed" and view.filed is not None
    assert view.filed.transfer_ticket == result.transfer_ticket
    # one accepted return per year: a second real send is refused
    _refused("elster.already_sent", box.send, sha)


def test_a_rejected_send_leaves_the_year_unfiled(box):
    sha = box.ready()
    box.runner.script.append(
        RunResult(
            answer={
                "ok": False,
                "code": 610001002,
                "stage": "process",
                "eric_version": "45.2.6.0",
                "messages": [
                    {
                        "kind": "error",
                        "field": "E0100401",
                        "id": "100500",
                        "text": "Steuernummer 9198011310010 und ID 01234567790 passen nicht",
                    }
                ],
            },
            error="elster.eric_error",
            seconds=0.1,
            peak_mb=None,
        )
    )
    result = box.send(sha)
    assert (result.outcome, result.eric_code, result.transfer_ticket) == (
        "rejected",
        610001002,
        None,
    )
    assert "9198011310010" not in result.messages[0].text
    assert "01234567790" not in result.messages[0].text
    assert box.view().status == "not_filed"


def test_a_send_that_died_is_unknown_never_retried_and_answered_once(box, monkeypatch):
    sha = box.ready()

    def died(request, **kwargs):
        if request["kind"] != "send":
            return box.runner(request, **kwargs)  # the PIN check before the started row
        raise RuntimeError("the API process went away")  # nothing after the started row

    with monkeypatch.context() as m:
        m.setattr(elster, "RUN", died)
        with pytest.raises(RuntimeError):
            box.send(sha)
    assert [(r.phase, r.outcome) for r in box.rows() if r.purpose == "send"] == [("started", None)]
    view = box.view()
    assert view.status == "outcome_unknown" and view.unknown is not None
    # Mein ELSTER does not list returns sent by other software: ask the tax office
    assert view.unknown_todo == (
        "Es ist unklar, ob die Erklärung angekommen ist. Bitte beim Finanzamt Testfinanzamt"
        " OF-Bereich München nachfragen, ob am "
        + view.unknown.recorded_at.astimezone(elster.LOCAL_TIME_ZONE).strftime("%d.%m.%Y")
        + " eine Einkommensteuererklärung 2026 elektronisch eingegangen ist."
    )
    assert "Mein ELSTER" not in view.unknown_todo
    assert "elster.outcome_unknown" in {i.code for i in view.blockers}
    _refused("elster.outcome_unknown", box.send, sha)  # never retried
    _refused("elster.outcome_unknown", box.send, sha, test=True)
    # the child process may still run: no answer until the call's time is over (finding 7)
    resolve = (elster.resolve_unknown, 2026, False)
    _refused(elster.CALL_MAY_STILL_RUN, box.cmd, *resolve, settings=SETTINGS, today=TODAY)
    monkeypatch.setattr(elster, "TIMEOUT_S", -elster.CALL_GRACE_S - 1.0)  # the time is over
    box.cmd(*resolve, settings=SETTINGS, today=TODAY)
    _refused(
        elster.NOTHING_TO_ANSWER,
        box.cmd,
        elster.resolve_unknown,
        2026,
        True,
        settings=SETTINGS,
        today=TODAY,
    )
    view = box.view()
    assert view.status == "not_filed"
    # the old confirmations name a closed send: a new send needs them again
    assert not view.sender_confirmed and not view.other_owner_confirmed
    _refused(elster.PREVIEW_STALE, box.send, sha)


def test_a_crash_after_the_call_is_unknown_and_arrived_files_the_year(box):
    sha = box.ready()
    box.runner.script.append(
        RunResult(answer=None, error=process.CRASHED, seconds=1.0, peak_mb=None)
    )
    result = box.send(sha)
    assert result.outcome == "unknown" and result.eric_code is None
    finished = [r for r in box.rows() if r.phase == "finished" and r.purpose == "send"]
    assert [r.outcome for r in finished] == ["unknown"]
    view = box.cmd(elster.resolve_unknown, 2026, True, settings=SETTINGS, today=TODAY)
    assert view.status == "filed"
    answered = [r for r in box.rows() if r.phase == "answered"]
    assert [(r.outcome, r.follows_id, r.recorded_by) for r in answered] == [
        ("ok", finished[0].id, box.member)
    ]


def test_a_call_in_flight_refuses_a_send_and_an_answer(box):
    sha = box.ready()
    box.runner.script.append(RunResult(answer=None, error=process.TIMEOUT, seconds=1, peak_mb=None))
    box.send(sha)  # unknown
    with elster.held(box.engine, box.ws):
        assert box.view().call_in_flight
        _refused(elster.CALL_IN_FLIGHT, box.send, sha)
        _refused(
            elster.CALL_IN_FLIGHT,
            box.cmd,
            elster.resolve_unknown,
            2026,
            True,
            settings=SETTINGS,
            today=TODAY,
        )
        _refused(
            elster.CALL_IN_FLIGHT,
            elster.validate,
            box.session,
            SETTINGS,
            box.store,
            2026,
            today=TODAY,
        )
    assert not box.view().call_in_flight
    box.cmd(elster.resolve_unknown, 2026, True, settings=SETTINGS, today=TODAY)


def test_a_changed_fact_voids_the_preview(box):
    sha = box.ready()
    box.suffix = "\n"  # a fact changed since the preview: another XML, another hash
    _refused(elster.PREVIEW_STALE, box.send, sha)
    new = box.view().xml_sha256
    assert new != sha
    # not confirmed (nor validated) yet: the check's order names the other owner first
    _refused("elster.other_owner_unconfirmed", box.send, new)
    assert [r for r in box.rows() if r.purpose == "send"] == []


def test_a_test_send_has_the_test_mark_and_never_files(box):
    sha = box.ready(live=False)
    _refused("elster.live_off", box.send, sha)
    result = box.send(sha, test=True)
    assert result.outcome == "ok" and result.test_mark
    request = box.runner.requests[-1]
    assert request["live"] is False and "Testmerker" in request["xml"]
    rows = [r for r in box.rows() if r.purpose == "test_send"]
    sent = hashlib.sha256(request["xml"].encode()).hexdigest()
    assert all(r.test_mark and r.xml_sha256 == sent for r in rows)
    assert box.view().status == "not_filed"
    types = box.query(lambda c: c.execute(select(event_table.c.type)).scalars().all())
    assert "elster.test_sent" in types and "elster.sent" not in types


def test_the_pin_is_never_stored_logged_or_returned(box, caplog):
    """elster_send_state.yaml pin_absent_from_events_logs_and_rows."""
    case = {c.name: c for c in phase12.load("elster_send_state").cases}[
        "pin_absent_from_events_logs_and_rows"
    ]
    pin = case.action.send.pin
    caplog.set_level(logging.DEBUG)
    sha = box.ready()
    result = box.send(sha, test=True, pin=pin)
    assert result.outcome == case.result
    assert pin not in caplog.text and pin not in result.model_dump_json()
    with workspace_transaction(box.engine, box.ws) as conn:
        for table in ("event", "elster_transmission", "elster_confirmation", "document"):
            dump = conn.execute(text(f"SELECT coalesce(json_agg(t)::text, '') FROM {table} t"))
            assert pin not in dump.scalar_one(), table
        cipher = conn.execute(select(certificate_table.c.ciphertext)).scalar_one()
        assert pin.encode() not in bytes(cipher)
    for path in box.store.root.rglob("*"):
        if path.is_file():
            assert pin.encode() not in path.read_bytes(), path


def test_the_year_is_read_from_the_workspace(box, monkeypatch):
    """The real seam: an empty workspace builds and names its gaps; no XML, no validation."""
    monkeypatch.setattr(elster, "READ_YEAR", elster.read_year)
    monkeypatch.setattr(elster, "_hersteller_id", lambda conn, settings: "40404")
    started = time.perf_counter()
    view = box.view()
    print(f"return view on an empty workspace: {(time.perf_counter() - started) * 1000:.0f} ms")
    assert view.xml_sha256 is None and view.fields == []
    assert "elster.gap" in {i.code for i in view.blockers}
    _refused(elster.NOT_BUILT, elster.validate, box.session, SETTINGS, box.store, 2026, today=TODAY)


# --- Every case's rows go into the table ---------------------------------------------------


@pytest.mark.parametrize(
    "name", [c.name for c in phase12.load("elster_send_state").cases if c.log or c.writes]
)
def test_the_fixtures_rows_fit_the_table(box, name):
    """elster_send_state.yaml: the log and the writes of each case are rows migration 0077's
    checks and keys accept."""
    case = {c.name: c for c in phase12.load("elster_send_state").cases}[name]
    ids: dict[str, uuid.UUID] = {}
    last_started: dict[str, uuid.UUID] = {}
    with workspace_transaction(box.engine, box.ws) as conn:
        for n, row in enumerate([*case.log, *case.writes]):
            if row.confirm is not None:
                c = row.confirm
                conn.execute(
                    insert(confirmation_table).values(
                        workspace_id=box.ws,
                        tax_year=2026,
                        xml_sha256=hashlib.sha256(c.hash.encode()).hexdigest() if c.hash else None,
                        role=c.role,
                        waiver_key=c.waiver_key,
                        recorded_at=box_now(n),
                        recorded_by=box.member,
                    )
                )
                continue
            t = row.transmission
            row_id = uuid.uuid4()
            # a row without `follows` follows the last started row of its purpose
            follows = ids[t.follows] if t.follows else None
            if follows is None and t.phase != "started":
                follows = last_started[t.purpose]
            link = sha = None
            if follows is not None:
                link, sha = conn.execute(
                    select(transmission_table.c.link, transmission_table.c.xml_sha256).where(
                        transmission_table.c.id == follows
                    )
                ).one()
            if t.hash:
                sha = hashlib.sha256(t.hash.encode()).hexdigest()
            finished = t.phase == "finished"
            conn.execute(
                insert(transmission_table).values(
                    id=row_id,
                    workspace_id=box.ws,
                    tax_year=2026,
                    purpose=t.purpose,
                    phase=t.phase,
                    follows_id=follows,
                    follows_link=link,
                    xml_sha256=sha,
                    outcome=t.outcome,
                    eric_code=0 if finished and t.outcome != "unknown" else None,
                    transfer_ticket="et-1" if finished and t.outcome == "ok" else None,
                    eric_version="45.2.6.0",
                    test_mark=t.test_mark,
                    owner_id=box.a.id if t.purpose != "validate" else None,
                    recorded_at=box_now(n),
                    recorded_by=box.member if t.phase == "answered" else None,
                )
            )
            ids[t.id or f"row{n}"] = row_id
            if t.phase == "started":
                last_started[t.purpose] = row_id


def box_now(n: int):
    from datetime import UTC, datetime, timedelta

    return datetime(2027, 3, 1, 9, tzinfo=UTC) + timedelta(minutes=n)


# --- The certificate's reminder and an unreadable one --------------------------------------


def test_the_certificate_expiry_is_a_reminder_60_days_before(box):
    from hausbuch.services.reminders import list_reminders

    data = fake.certificate(PIN, valid_until="2027-04-20")
    checked = elster.check_certificate(data, PIN, today=TODAY)
    box.cmd(elster.store_certificate, box.a.id, data, checked, settings=SETTINGS)
    found = [
        r for r in box.query(list_reminders, TODAY) if r.kind.value == "elster.certificate_expiry"
    ]
    assert [(r.scope_id, r.due_on, r.visible_from, r.label_args) for r in found] == [
        (box.a.id, date(2027, 4, 20), date(2027, 2, 19), {"valid_until": "2027-04-20"})
    ]
    box.cmd(elster.delete_certificate, box.a.id)
    assert not [
        r for r in box.query(list_reminders, TODAY) if r.kind.value == "elster.certificate_expiry"
    ]


def test_an_unreadable_certificate_is_a_zu_pruefen_card(box):
    box.certificate()
    assert box.query(elster.unreadable_inbox_items, SETTINGS) == []
    rotated = SimpleNamespace(session_key=bytes(range(2, 34)))
    (card,) = box.query(elster.unreadable_inbox_items, rotated)
    assert card.kind.value == "app_secret_unreadable" and "ELSTER" in card.reasoning


# --- The real read of the year: the check's facts from the workspace ------------------------


def _seed_year(box: Box) -> None:
    """A coin sold within a year and one sold after a year, a staking reward, a depot
    distribution without tax, a flat sold within ten years."""
    from datetime import UTC, datetime
    from decimal import Decimal

    from db.test_services_holdings import _account, _asset, _movement

    from hausbuch.db.tables import asset as asset_table
    from hausbuch.db.tables import property_ as property_table
    from hausbuch.schemas.enums import AccountKind
    from hausbuch.schemas.property import Address, PropertyCreate
    from hausbuch.services.properties import create_property

    def at(day: str):
        return datetime.fromisoformat(day).replace(hour=12, tzinfo=UTC)

    def seed(ctx):
        exchange = _account(ctx, AccountKind.EXCHANGE, "Börse")
        btc = _asset(ctx, "BTC", "Bitcoin")
        eth = _asset(ctx, "ETH", "Ether")
        _movement(ctx, exchange, btc, "1", at("2024-01-10"))
        _movement(ctx, exchange, btc, "-0.5", at("2026-02-01"))  # held two years: free
        _movement(ctx, exchange, eth, "2", at("2026-01-10"))
        _movement(ctx, exchange, eth, "-1", at("2026-06-01"))  # within a year: blocks
        _movement(ctx, exchange, eth, "0.1", at("2026-07-01"), kind="staking_reward")
        depot = _account(ctx, AccountKind.DEPOT, "Depot")
        etf = ctx.conn.execute(
            insert(asset_table)
            .values(workspace_id=ctx.workspace_id, kind="etf", name="Welt-ETF", isin="IE00B4L5Y983")
            .returning(asset_table.c.id)
        ).scalar_one()
        _movement(ctx, depot, etf, "0", at("2026-03-15"), kind="distribution")
        flat = create_property(
            ctx,
            PropertyCreate(
                label="Wohnung Beispiel",
                kind="etw",
                address=Address(
                    street="Beispielweg", house_number="1", postal_code="10115", city="Berlin"
                ),
                build_year=1990,
                notarized_on=date(2020, 5, 1),
                purchase_date=date(2020, 6, 1),
                purchase_price=Decimal("200000.00"),
            ),
        )
        ctx.conn.execute(
            property_table.update()
            .where(property_table.c.id == flat.id)
            .values(ownership_ended_on=date(2026, 9, 30))
        )

    box.cmd(seed)


def test_the_year_is_read_with_its_coins_capital_and_sale(box, monkeypatch):
    monkeypatch.setattr(elster, "READ_YEAR", elster.read_year)
    monkeypatch.setattr(elster, "_hersteller_id", lambda conn, settings: "40404")
    _seed_year(box)
    box.query(elster.read_year, SETTINGS, 2026, today=TODAY)  # the rule files load once
    started = time.perf_counter()
    year = box.query(elster.read_year, SETTINGS, 2026, today=TODAY)
    print(
        f"read_year with coins, a depot and a sale: {(time.perf_counter() - started) * 1000:.0f} ms"
    )
    facts = year.facts
    assert sorted((d.bought_on, d.sold_on) for d in facts["crypto_disposals"]) == [
        (date(2024, 1, 10), date(2026, 2, 1)),
        (date(2026, 1, 10), date(2026, 6, 1)),
    ]
    assert facts["crypto_rewards"] == [date(2026, 7, 1)]
    assert [(c.kind, c.tax_withheld) for c in facts["capital"]] == [("distribution", False)]
    assert [(p.bought_on, p.sold_on) for p in facts["properties_sold"]] == [
        (date(2020, 5, 1), date(2026, 9, 30))
    ]
    started = time.perf_counter()
    view = box.view()
    print(
        "return view with coins, a depot and a sale:",
        f"{(time.perf_counter() - started) * 1000:.0f} ms",
    )
    codes = {i.code for i in view.blockers}
    assert {
        "elster.crypto_disposal",
        "elster.crypto_rewards",
        "elster.capital_untaxed",
        "elster.property_sold",
    } <= codes


def test_a_wrong_pin_is_refused_before_the_started_row(box):
    """Review of 15 Dec 2026: ERiC checks the PIN before anything is written, so a wrong PIN
    leaves no transmission row and the confirmations stand; the retry goes out."""
    sha = box.ready()
    _refused(elster.PIN_WRONG, box.send, sha, pin="not-the-pin")
    assert [r for r in box.rows() if r.purpose == "send"] == []
    view = box.view()
    assert view.sender_confirmed and view.other_owner_confirmed
    sent = box.send(sha)
    assert sent.outcome == "ok" and box.view().status == "filed"
    assert [r["kind"] for r in box.runner.requests[-2:]] == ["cert_check", "send"]


def test_a_failed_real_send_closes_the_confirmations(box):
    """Every real started row closes the confirmations before it (send_state's boundary),
    also when ERiC then fails before anything left: both are given again, then the same XML
    goes out (its stored copy is the same document)."""
    sha = box.ready()
    box.runner.script += [
        RunResult(
            answer={"ok": False, "code": 610101278, "stage": "process"},
            error="elster.eric_error",
            seconds=0,
            peak_mb=None,
        ),
    ]
    failed = box.send(sha)
    assert (failed.outcome, failed.eric_code) == ("failed", 610101278)
    _refused(elster.PREVIEW_STALE, box.send, sha)
    for role in ("sender", "other_owner"):
        box.cmd(elster.confirm, 2026, sha, role, settings=SETTINGS, today=TODAY)
    sent = box.send(sha)
    assert sent.outcome == "ok" and sent.xml_document_id == failed.xml_document_id
    assert box.view().status == "filed"


def test_an_unknown_outcome_keeps_what_came_back(box):
    """Review finding 3: ERiC's code and the ticket stay empty (0077's CHECK), the server's
    answer, the PDF and the server's code are kept as evidence."""
    sha = box.ready()
    box.runner.script.append(
        RunResult(
            answer={
                "ok": False,
                "code": 610201125,  # the reply could not be decrypted: not known
                "stage": "process",
                "server_codes": [{"code": "571", "text": "…"}],
            },
            error="elster.eric_error",
            seconds=1,
            peak_mb=None,
            pdfs={"eric.pdf": b"%PDF-1.4 receipt"},
            files={"server_answer.xml": b"<Antwort>unklar</Antwort>"},
        )
    )
    result = box.send(sha)
    assert (result.outcome, result.eric_code, result.transfer_ticket) == ("unknown", None, None)
    assert result.receipt_document_id and result.answer_document_id
    (row,) = [r for r in box.rows() if r.phase == "finished" and r.purpose == "send"]
    assert (row.receipt_document_id, row.answer_document_id, row.server_code) == (
        result.receipt_document_id,
        result.answer_document_id,
        "571",
    )
    assert box.view().status == "outcome_unknown"


class FailingSecondPut:
    """A blob store whose second write fails (the receipt after the XML went in)."""

    def __init__(self, inner):
        self.inner, self.puts = inner, 0

    def put(self, key, data, media_type):
        self.puts += 1
        if self.puts == 2:
            raise OSError("disk full")
        return self.inner.put(key, data, media_type)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def test_the_finished_row_survives_a_storage_failure(box, caplog):
    """Review finding 2: the originals go first in their own transaction; when that fails,
    the finished row is still written with its outcome and ticket, without the links."""
    sha = box.ready()
    box.store = FailingSecondPut(box.store)
    caplog.set_level(logging.ERROR)
    result = box.send(sha)
    assert result.outcome == "ok" and result.transfer_ticket
    assert result.xml_document_id and result.receipt_document_id is None
    (row,) = [r for r in box.rows() if r.phase == "finished" and r.purpose == "send"]
    assert (row.outcome, row.transfer_ticket, row.receipt_document_id) == (
        "ok",
        result.transfer_ticket,
        None,
    )
    assert "elster.originals_not_stored" in caplog.text and PIN not in caplog.text
    assert box.view().status == "filed"


def test_documents_named_by_a_transmission_cannot_be_deleted(box):
    """Review finding 6: the XML sent, ERiC's protocol and ELSTER's answer stay."""
    from hausbuch.services import documents

    sha = box.ready()
    box.runner.script.append(
        RunResult(
            answer={
                "ok": True,
                "code": 0,
                "stage": "process",
                "transfer_ticket": "tt-1",
                "server_codes": [],
            },
            error=None,
            seconds=1,
            peak_mb=None,
            pdfs={"eric.pdf": b"%PDF-1.4 protocol"},
            files={"server_answer.xml": b"<Antwort>ok</Antwort>"},
        )
    )
    sent = box.send(sha)
    named = (sent.xml_document_id, sent.receipt_document_id, sent.answer_document_id)
    assert all(named)
    for document_id in named:
        assert documents.BLOCK_ELSTER in box.query(documents.deletion_blockers, document_id)
        with pytest.raises(documents.DocumentInUseError) as err:
            box.cmd(documents.delete_document, document_id)
        assert documents.BLOCK_ELSTER in err.value.codes


def test_deleting_a_document_keeps_the_file_of_an_elster_preview(box):
    """A document of the same bytes as a validation's preview PDF goes; the file row stays,
    so the preview can still be shown."""
    from hausbuch.db.tables import document_file
    from hausbuch.schemas.enums import DocumentSource
    from hausbuch.services import documents

    view = elster.validate(box.session, SETTINGS, box.store, 2026, today=TODAY)
    pdf = box.query(elster.preview_pdf, box.store, 2026, view.xml_sha256)
    doc = box.cmd(
        documents.upload_document,
        box.store,
        pdf,
        media_type="application/pdf",
        source=DocumentSource.UPLOAD,
    )
    assert box.cmd(documents.delete_document, doc.id) is None  # nothing to discard
    sha = hashlib.sha256(pdf).digest()
    assert box.query(
        lambda c: c.scalar(select(document_file.c.sha256).where(document_file.c.sha256 == sha))
    )
    assert box.query(elster.preview_pdf, box.store, 2026, view.xml_sha256) == pdf


# An invented Bavarian office and tax number (not ELSTER's test ones): the "real" return.
REAL_OFFICE, REAL_TAX_NUMBER = "9101", "9101012345670"


def test_a_test_send_is_a_test_case(box):
    """Review of 15 Dec 2026 (handbook §6.5.4/§6.5.5): a test send goes to the state's test
    office under a test tax number; the identification numbers stay; its rows and stored copy
    name the XML sent; the preview keeps the real return."""
    box.household = {"tax_office": REAL_OFFICE, "tax_number": REAL_TAX_NUMBER}
    sha = box.ready(live=False)
    real_xml = box.query(lambda c: elster.READ_YEAR(c, SETTINGS, 2026, today=TODAY).xml_for(False))
    assert REAL_TAX_NUMBER in real_xml and f">{REAL_OFFICE}<" in real_xml
    result = box.send(sha, test=True)
    assert result.outcome == "ok"
    xml = box.runner.requests[-1]["xml"]
    assert REAL_TAX_NUMBER not in xml and f">{REAL_OFFICE}<" not in xml
    # both owners have religion code 11 in the synthetic household: table 6-5's 198/113/10045
    assert "9198011310045" in xml and ">9198<" in xml
    assert "700000004" in xml
    year = box.query(lambda c: elster.READ_YEAR(c, SETTINGS, 2026, today=TODAY))
    for owner in year.inputs.owners:
        assert owner.identity.idnr in xml
    sent = hashlib.sha256(xml.encode()).hexdigest()
    assert sent != sha
    rows = [r for r in box.rows() if r.purpose == "test_send"]
    assert {r.xml_sha256 for r in rows} == {sent}
    stored = box.store.get(
        box.query(
            lambda c: c.scalar(
                text(
                    "SELECT f.storage_key FROM document d JOIN document_file f"
                    " ON f.sha256 = d.file_sha256 WHERE d.id = :id"
                ),
                {"id": result.xml_document_id},
            )
        )
    )
    assert stored == xml.encode()
    view = box.view()
    assert view.xml_sha256 == sha and view.status == "not_filed"


def test_a_test_send_of_any_state_goes_to_bavarias_test_office(box):
    """Decision of 15 Dec 2026: table 6-5's numbers are the only documented test case, so a
    household of another state tests against 9198 too, with Ziel BY."""
    box.household = {"tax_office": "5101", "tax_number": "5101012345678"}
    sha = box.ready(live=False)
    assert box.view().test_send_offered
    assert box.send(sha, test=True).outcome == "ok"
    xml = box.runner.requests[-1]["xml"]
    assert "5101012345678" not in xml and ">5101<" not in xml
    assert ">9198<" in xml and "9198011310045" in xml and "<Ziel>BY</Ziel>" in xml


def test_a_test_send_without_a_test_case_is_neither_offered_nor_sent(box):
    """Table 6-5 lists no married couple of religions ev and none (02, 11): the view does not
    offer a test send, and one sent anyway is refused before the PIN check and any row."""
    box.religions = {"A": "02", "B": "11"}
    sha = box.ready(live=False)
    assert not box.view().test_send_offered
    before = len(box.runner.requests)
    _refused(elster.TEST_CASE_UNAVAILABLE, box.send, sha, test=True)
    assert len(box.runner.requests) == before  # not even the PIN check
    assert [r for r in box.rows() if r.purpose == "test_send"] == []
    box.religions = {}
    assert box.view().test_send_offered  # a household the table lists


def test_an_unknown_test_send_of_another_hash_stays_open_and_is_answered(box):
    box.household = {"tax_office": REAL_OFFICE, "tax_number": REAL_TAX_NUMBER}
    sha = box.ready(live=False)
    box.runner.script.append(
        RunResult(answer=None, error=process.CRASHED, seconds=1.0, peak_mb=None)
    )
    result = box.send(sha, test=True)
    assert result.outcome == "unknown"
    box.cmd(elster.resolve_unknown, 2026, False, settings=SETTINGS, today=TODAY)
    answered = [r for r in box.rows() if r.phase == "answered"]
    assert [(r.purpose, r.outcome) for r in answered] == [("test_send", "not_arrived")]
    assert answered[0].xml_sha256 != sha  # the test case's hash, carried from its call
    resolve = (elster.resolve_unknown, 2026, True)
    _refused(elster.NOTHING_TO_ANSWER, box.cmd, *resolve, settings=SETTINGS, today=TODAY)
    assert box.send(sha, test=True).outcome == "ok"


def test_without_dev_shm_a_send_is_refused_before_the_started_row(box, monkeypatch):
    sha = box.ready()

    def no_memory(request, **kwargs):
        if request.get("certificate", {}).get("pfx_b64"):
            return RunResult(
                answer=None, error=process.MEMORY_DIR_MISSING, seconds=0.0, peak_mb=None
            )
        return box.runner(request, **kwargs)

    monkeypatch.setattr(elster, "RUN", no_memory)
    _refused(elster.MEMORY_DIR_MISSING, box.send, sha)
    assert [r for r in box.rows() if r.purpose == "send"] == []
