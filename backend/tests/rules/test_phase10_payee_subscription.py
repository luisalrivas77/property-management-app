"""„Abo“ on a payee (docs/phases/phase-10.md §7.35 (a), D455–D461): rules/recurring/series's
`held_by` and `recurring` against tests/fixtures/phase10/payee_subscription.yaml, and the one-off
step a covered payment reaches (rules/health/one_offs.is_one_off)."""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

import fixture_models_phase10 as phase10
import pytest

from hausbuch.rules.health.one_offs import is_one_off
from hausbuch.rules.recurring import SeriesMark, recurring
from hausbuch.rules.recurring.judgement import CONFIDENCE
from hausbuch.rules.recurring.series import (
    PayeeAnswer,
    PayeeAnswers,
    SeriesJudged,
    SpendingLine,
    held_by,
)
from hausbuch.schemas.recurring import (
    RecurringInterval,
    SeriesSource,
    SpendingJudgementKind,
    SpendingMarkAnswer,
)

FIXTURE = phase10.load("payee_subscription")
ACCOUNT = uuid5(NAMESPACE_URL, "hausbuch:test:payee_subscription:account")
STORED = datetime(2026, 12, 8, 9, 0, tzinfo=UTC)  # the first answer's time; one minute apart


def _lines(case) -> list[SpendingLine]:  # noqa: ANN001
    return [
        SpendingLine(
            allocation_id=uuid5(NAMESPACE_URL, f"{case.id}:allocation:{i}"),
            transaction_id=uuid5(NAMESPACE_URL, f"{case.id}:transaction:{i}"),
            account_id=ACCOUNT,
            account_label="Girokonto",
            booked_on=p.date,
            payee=p.payee,
            purpose=p.purpose,
            category=p.category,
            amount=-p.amount,
        )
        for i, p in enumerate(case.payments)
    ]


def _answers(case) -> tuple[list[SeriesMark], list[PayeeAnswer]]:  # noqa: ANN001
    series: list[SeriesMark] = []
    payees: list[PayeeAnswer] = []
    for i, a in enumerate(case.answers):
        at = STORED + timedelta(minutes=i)
        answer = SpendingMarkAnswer(a.answer)
        if a.interval is None:
            payees.append(PayeeAnswer(a.key, answer, a.amount, at))
        else:
            series.append(SeriesMark(a.key, a.interval, answer, at.date(), at))
    return series, payees


def _judged(case, lines) -> dict:  # noqa: ANN001
    return {
        lines[i].allocation_id: SeriesJudged(
            SpendingJudgementKind(j.kind), CONFIDENCE[j.confidence], j.interval, "Abo"
        )
        for i, j in case.judgements.items()
    }


def _listed(rows) -> list[dict]:  # noqa: ANN001
    return [
        {
            "key": s.key,
            "interval": s.interval,
            "source": s.source.value,
            "payments": s.payments,
            "last_amount": s.last_amount,
            "yearly_total": s.yearly_total,
        }
        for s in rows
    ]


@pytest.mark.parametrize("case", FIXTURE.cases, ids=lambda c: c.id)
def test_payee_subscription(case):
    lines = _lines(case)
    series, payees = _answers(case)
    judged = _judged(case, lines)
    index = {li.allocation_id: i for i, li in enumerate(lines)}

    held = held_by(lines, series, judged, case.today, payees)
    assert {index[i]: s.value for i, s in held.items()} == case.expect.held

    view = recurring(
        lines,
        series,
        today=case.today,
        history_start=None,
        judged=judged,
        payees=payees,
        one_offs=frozenset(lines[i].allocation_id for i in case.one_off_marks),
    )
    assert _listed(view.series) == [x.model_dump() for x in case.expect.shown]
    assert _listed(view.hidden) == [x.model_dump() for x in case.expect.hidden]

    read = PayeeAnswers(payees)
    regular = [
        i
        for i, li in enumerate(lines)
        if (a := read.counting(li)) is not None and a.answer is SpendingMarkAnswer.PAYEE_REGULAR
    ]
    assert regular == case.expect.regular

    one_off = [
        i
        for i, li in enumerate(lines)
        if is_one_off(
            mark=SpendingMarkAnswer.ONE_OFF if i in case.one_off_marks else None,
            payee_regular=i in regular,
            amount=-li.amount,
            code=li.category,
            in_series=li.allocation_id in held,
            judgement=None,
            median_month=Decimal("0.00"),
        ).one_off
    ]
    assert one_off == case.expect.one_off


def test_no_answers_change_nothing():
    """Without a payee answer the rule returns what it did before §7.35: no `mark` series."""
    case = FIXTURE.cases[0]
    lines = _lines(case)
    view = recurring(lines, [], today=case.today, history_start=None)
    assert view.series == [] and held_by(lines, [], {}, case.today) == {}
    assert SeriesSource.MARK.value == "mark" and RecurringInterval.MONTHLY.value == "monthly"
