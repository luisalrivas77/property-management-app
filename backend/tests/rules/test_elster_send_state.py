"""Phase 12 §10 against elster_send_state.yaml (D689, D694, D695 as amended): the pure state
around a send (rules/tax/elster/send_state.py). The check's other inputs are the clean year of
elster_blockers.yaml, so only the case's state decides. The two cases about stored secrets
(the certificate's binding, the PIN in events, rows and logs) need the database and run in
tests/db/test_services_elster_send.py, which also replays every case's rows into the table."""

import hashlib

import fixture_models_phase12 as phase12
import pytest
from rules.test_elster_blockers import CASES as BLOCKER_CASES
from rules.test_elster_blockers import RULE_SET, inputs_of

from hausbuch.rules.tax.elster import blockers, send_state
from hausbuch.rules.tax.elster.send_state import Call, Confirmation

FIXTURE = phase12.load("elster_send_state")
CASES = {c.name: c for c in FIXTURE.cases}
DB_ONLY = {"certificate_bound_to_workspace_and_owner"}
TICKET_ANSWER = {"ok": True, "code": 0, "stage": "process", "transfer_ticket": "et-1"}
RUNNER = {
    "ok": TICKET_ANSWER,
    "rejected": {"ok": False, "code": 610001002, "stage": "process"},
    "crash": None,
}


def digest(label: str | None) -> str | None:
    return None if label is None else hashlib.sha256(label.encode()).hexdigest()


def log_of(case) -> tuple[list[Call], list[Confirmation]]:
    calls, confirmations = [], []
    for at, row in enumerate(case.log):
        if row.confirm is not None:
            c = row.confirm
            confirmations.append(
                Confirmation(c.role, at, xml_sha256=digest(c.hash), waiver_key=c.waiver_key)
            )
        else:
            t = row.transmission
            calls.append(
                Call(
                    id=t.id or f"row{at}",
                    purpose=t.purpose,
                    phase=t.phase,
                    test_mark=t.test_mark,
                    at=at,
                    xml_sha256=digest(t.hash),
                    follows_id=t.follows,
                    outcome=t.outcome,
                )
            )
    return calls, confirmations


def issues_for(case, log: send_state.SendLog, test: bool):
    inputs = inputs_of(BLOCKER_CASES["clean_year_no_blockers"]).model_copy(
        update={
            "purpose": "test_send" if test else "send",
            "live": case.state.live,
            "library_beta": case.state.library_beta,
            "other_owner_confirmed": log.other_owner_confirmed,
            "already_sent": log.filed,
            "outcome_unknown": bool(log.unknown),
            "waivers": list(log.waivers),
        }
    )
    return blockers.check(inputs, RULE_SET)


def run_case(case):
    """(result, writes as tuples, status after) of one case through the pure state."""
    calls, confirmations = log_of(case)
    current = digest(case.current_hash)
    action = case.action
    writes: list[tuple] = []
    if action.send is not None:
        test = action.send.test
        request_hash = digest(action.send.hash)
        log = send_state.read_log(calls, confirmations, request_hash)
        refused = send_state.refusal(
            log,
            test=test,
            request_hash=request_hash,
            current_hash=current,
            in_flight=case.state.call_in_flight,
            issues=issues_for(case, log, test),
        )
        if refused is not None:
            return refused, writes, None
        purpose = "test_send" if test else "send"
        started = Call("new", purpose, "started", test, len(case.log), request_hash)
        outcome, _ = send_state.outcome_of(purpose, RUNNER[action.runner or "ok"])
        finished = Call(
            "new2", purpose, "finished", test, len(case.log) + 1, request_hash, "new", outcome
        )
        calls += [started, finished]
        writes += [
            (purpose, "started", request_hash, None, test),
            (purpose, "finished", request_hash, outcome, test),
        ]
    elif action.resolve_unknown is not None:
        target, refused = send_state.answer_target(calls, in_flight=case.state.call_in_flight)
        if refused is not None:
            return refused, writes, None
        outcome = "ok" if action.resolve_unknown["arrived"] else "not_arrived"
        calls.append(
            Call(
                "answer",
                target.purpose,
                "answered",
                target.test_mark,
                len(case.log),
                target.xml_sha256,
                target.id,
                outcome,
            )
        )
        writes.append((target.purpose, "answered", target.id, outcome, target.test_mark))
    status = send_state.read_log(calls, confirmations, current).status
    return "ok", writes, status


def expected_writes(case) -> list[tuple]:
    out = []
    for row in case.writes:
        t = row.transmission
        third = t.follows if t.phase == "answered" else digest(t.hash)
        out.append((t.purpose, t.phase, third, t.outcome, t.test_mark))
    return out


@pytest.mark.parametrize("name", sorted(set(CASES) - DB_ONLY))
def test_the_send_state_meets_elster_send_state(name):
    case = CASES[name]
    result, writes, status = run_case(case)
    assert result == case.result
    # the PIN case lists no rows (it checks where the PIN is not); every other case lists all
    if not case.pin_absent_from:
        assert writes == expected_writes(case)
    if case.status is not None:
        assert status == case.status
    if case.action.send is not None and case.action.send.pin is not None:
        assert case.action.send.pin not in repr(writes)


@pytest.mark.parametrize(
    ("answer", "purpose", "expected"),
    [
        (None, "send", ("unknown", None)),
        ({"ok": False, "error": "elster.live_refused", "code": None}, "send", ("unknown", None)),
        (TICKET_ANSWER, "send", ("ok", 0)),
        ({"ok": True, "code": 0, "stage": "process"}, "send", ("unknown", None)),
        ({"ok": False, "code": 610101283, "stage": "process"}, "send", ("unknown", None)),
        ({"ok": False, "code": 610101210, "stage": "process"}, "send", ("rejected", 610101210)),
        ({"ok": False, "code": 610101292, "stage": "process"}, "send", ("rejected", 610101292)),
        ({"ok": False, "code": 610101278, "stage": "process"}, "send", ("failed", 610101278)),
        ({"ok": False, "code": 610201106, "stage": "process"}, "send", ("failed", 610201106)),
        ({"ok": False, "code": 610201107, "stage": "process"}, "test_send", ("failed", 610201107)),
        ({"ok": False, "code": 610201106, "stage": "certificate"}, "send", ("failed", 610201106)),
        ({"ok": False, "code": 610001002, "stage": "process"}, "send", ("rejected", 610001002)),
        ({"ok": False, "code": 610301200, "stage": "process"}, "send", ("rejected", 610301200)),
        ({"ok": False, "code": 610001002, "stage": "init"}, "send", ("failed", 610001002)),
        # the default is „not known“: a print error, a general error, no memory, the reply's
        # decryption, a missing tag in the reply, an unlisted transfer code
        ({"ok": False, "code": 610501001, "stage": "process"}, "send", ("unknown", None)),
        ({"ok": False, "code": 610501010, "stage": "process"}, "test_send", ("unknown", None)),
        ({"ok": False, "code": 610001001, "stage": "process"}, "send", ("unknown", None)),
        ({"ok": False, "code": 610001013, "stage": "process"}, "send", ("unknown", None)),
        ({"ok": False, "code": 610201125, "stage": "process"}, "send", ("unknown", None)),
        ({"ok": False, "code": 610201109, "stage": "process"}, "send", ("unknown", None)),
        ({"ok": False, "code": 610201114, "stage": "process"}, "send", ("unknown", None)),
        ({"ok": False, "code": 610101295, "stage": "process"}, "send", ("unknown", None)),
        ({"ok": False, "code": 610101200, "stage": "process"}, "send", ("unknown", None)),
        ({"ok": True, "code": 0, "stage": "process"}, "validate", ("ok", 0)),
        # the Belegabruf's calls (step 4): OK without a ticket is ok, an error the send's table
        ({"ok": True, "code": 0, "stage": "process"}, "permission", ("ok", 0)),
        ({"ok": True, "code": 0, "stage": "process"}, "fetch", ("ok", 0)),
        (None, "fetch", ("unknown", None)),
        ({"ok": False, "code": 610201106, "stage": "certificate"}, "unlock", ("failed", 610201106)),
        ({"ok": False, "code": 610101278, "stage": "process"}, "permission", ("failed", 610101278)),
        ({"ok": False, "code": 610001002, "stage": "process"}, "fetch", ("rejected", 610001002)),
        ({"ok": False, "code": 610101200, "stage": "process"}, "permission", ("unknown", None)),
        ({"ok": False, "code": 610101200, "stage": "abholung"}, "fetch", ("unknown", None)),
        ({"ok": False, "code": 610201125, "stage": "decode"}, "fetch", ("unknown", None)),
        ({"ok": False, "code": 610001034, "stage": "init"}, "fetch", ("failed", 610001034)),
        ({"ok": False, "code": 610001002, "stage": "process"}, "validate", ("rejected", 610001002)),
        ({"ok": False, "code": 610001034, "stage": "init"}, "validate", ("failed", 610001034)),
    ],
)
def test_the_runners_answer_becomes_one_outcome(answer, purpose, expected):
    assert send_state.outcome_of(purpose, answer) == expected


def test_a_confirmation_before_a_closed_send_counts_for_nothing():
    calls = [
        Call("t1", "send", "started", False, 2, "h"),
        Call("a1", "send", "answered", False, 3, "h", "t1", "not_arrived"),
    ]
    old = [Confirmation("sender", 0, "h"), Confirmation("other_owner", 1, "h")]
    log = send_state.read_log(calls, old, "h")
    assert log.stale and not log.sender_confirmed and not log.other_owner_confirmed
    fresh = [*old, Confirmation("sender", 4, "h"), Confirmation("other_owner", 5, "h")]
    log = send_state.read_log(calls, fresh, "h")
    assert not log.stale and log.sender_confirmed and log.other_owner_confirmed


def test_a_real_send_needs_the_senders_own_confirmation_last():
    log = send_state.read_log([], [Confirmation("other_owner", 0, "h")], "h")
    assert (
        send_state.refusal(
            log, test=False, request_hash="h", current_hash="h", in_flight=False, issues=[]
        )
        == "elster.preview_stale"
    )
    assert (
        send_state.refusal(
            log, test=True, request_hash="h", current_hash="h", in_flight=False, issues=[]
        )
        is None
    )


def test_an_unknown_test_send_is_answered_after_any_real_one():
    calls = [
        Call("t1", "test_send", "started", True, 0, "h"),
        Call("s1", "send", "started", False, 1, "h"),
    ]
    target, refused = send_state.answer_target(calls, in_flight=False)
    assert refused is None and target.id == "s1"
    target, _ = send_state.answer_target(calls[:1], in_flight=False)
    assert target.id == "t1"
    log = send_state.read_log(calls[:1], [], "h")
    assert log.status == "not_filed" and log.test_unknown and not log.unknown
