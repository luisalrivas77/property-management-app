"""Phase 12 §9: the check before sending against elster_blockers.yaml (D697, D700, D703).
A case's year is the fixture's BlockerYear (the clean 2026 year changed where the case says),
turned into what the service gathers (ElsterCheckInputs)."""

import fixture_models_phase12 as phase12
import pytest

from hausbuch.rules.tax import registry
from hausbuch.rules.tax.elster import blockers
from hausbuch.schemas.elster import CapitalIncome, DraftFinding, ElsterCheckInputs, HeldDisposal

FIXTURE = phase12.load("elster_blockers")
CASES = {c.name: c for c in FIXTURE.cases}
RULE_SET = registry.rule_set(2026)


def inputs_of(case) -> ElsterCheckInputs:
    y = case.year
    return ElsterCheckInputs(
        tax_year=2026,
        today=y.today,
        purpose=case.purpose,
        pay=y.pay,
        crypto_disposals=[
            HeldDisposal(bought_on=d.bought_on, sold_on=d.sold_on) for d in y.crypto_disposals
        ],
        crypto_rewards=[r.booked_on for r in y.crypto_rewards],
        capital=[CapitalIncome(kind=c.kind, tax_withheld=c.tax_withheld) for c in y.capital],
        properties_sold=[
            HeldDisposal(bought_on=p.bought_on, sold_on=p.sold_on) for p in y.properties_sold
        ],
        answers=y.answers,
        owner_answers=y.owner_answers,
        open_questions=y.unanswered + y.proposed_unconfirmed,
        waivers=y.waivers,
        job_move_recorded=y.job_move_recorded,
        supported_persons=y.supported_persons,
        mapping_status=y.mapping_status,
        rule_files_provisional=y.rule_files_provisional,
        insurance=y.insurance,
        draft_findings=[DraftFinding(**f.model_dump()) for f in y.draft_findings],
        deduction_proposals_open=y.deduction_proposals_open,
        beleg_differs_kept=False,
        refund_changed=False,
        build_issues=[],
        live=y.live,
        library_beta=y.library_beta,
        certificate_valid=y.certificate_valid,
        notices_seen=y.notices_seen,
        other_owner_confirmed=y.other_owner_confirmed,
        already_sent=y.already_sent,
        outcome_unknown=False,
    )


@pytest.mark.parametrize("name", sorted(CASES))
def test_the_check_meets_elster_blockers(name):
    case = CASES[name]
    issues = blockers.check(inputs_of(case), RULE_SET)
    assert {i.code for i in issues if i.severity == "blocker"} == set(case.blockers)
    assert {i.code for i in issues if i.severity == "warning"} == set(case.warnings)
    for code, waiver in case.waivable.items():
        assert {i.waiver_key for i in issues if i.code == code} == {waiver}
    for waiver in case.recorded_waivers:
        assert waiver in case.year.waivers
        assert not any(i.waiver_key == waiver for i in issues)


def test_a_test_send_skips_only_the_real_send_blockers():
    case = CASES["clean_year_no_blockers"]
    inputs = inputs_of(case).model_copy(
        update={
            "purpose": "test_send",
            "live": False,
            "already_sent": True,
            "certificate_valid": False,
        }
    )
    assert [i.code for i in blockers.check(inputs, RULE_SET)] == [
        "elster.certificate_missing_or_expired"
    ]


def test_the_builders_gaps_are_merged_once():
    from hausbuch.schemas.elster import ElsterIssue

    gap = ElsterIssue(
        code="elster.gap", severity="blocker", params={"form": "Vorsatz", "key": "vorsatz.idnr"}
    )
    inputs = inputs_of(CASES["clean_year_no_blockers"]).model_copy(
        update={"build_issues": [gap, gap]}
    )
    assert blockers.check(inputs, RULE_SET) == [gap]


def test_a_removal_with_its_costs_recorded_blocks_nothing():
    inputs = inputs_of(CASES["clean_year_no_blockers"]).model_copy(
        update={"owner_answers": {"A": {"owner.job_move": "yes"}}}
    )
    assert [i.waiver_key for i in blockers.check(inputs, RULE_SET)] == ["job_move"]
    recorded = inputs.model_copy(update={"job_move_recorded": {"A": True}})
    assert blockers.check(recorded, RULE_SET) == []


def test_the_check_inputs_have_no_defaults_for_what_the_service_gathers():
    """D705 (12): an input the service forgot is an error, never a clean year."""
    import pydantic

    with pytest.raises(pydantic.ValidationError) as err:
        ElsterCheckInputs.model_validate({"tax_year": 2026})
    missing = {e["loc"][0] for e in err.value.errors() if e["type"] == "missing"}
    assert {
        "build_issues",
        "open_questions",
        "answers",
        "owner_answers",
        "insurance",
        "draft_findings",
        "job_move_recorded",
        "pay",
        "purpose",
    } <= missing


def test_every_question_the_check_reads_is_asked():
    """A „yes“ nobody can give blocks nothing: every key the check reads is a 2026 question."""
    asked = {q.key for q in registry.questionnaire(2026).questions}
    read = set(blockers.PLANNED_FORMS) | {
        blockers.JOB_MOVE_QUESTION,
        "household.capital_untaxed",
        "household.other_income",
    }
    assert read <= asked
    import inspect

    source = inspect.getsource(blockers)
    import re

    assert set(re.findall(r'"((?:household|owner|property)\.[a-z_]+)"', source)) <= asked
