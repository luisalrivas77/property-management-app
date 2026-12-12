"""rules/health/one_offs and the AI's series of rules/recurring/series against
tests/fixtures/phase10/spending_kind.yaml (docs/phases/phase-10.md §7.18 (e), (f); D333–D335),
and the judge job's answer read by rules/recurring/judgement."""

import json
from datetime import date
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

import fixture_models_phase10 as phase10
import pytest

from hausbuch.rules.health.one_offs import (
    EVERYDAY_CODES,
    RECURRING_CODES,
    KindJudged,
    code_months,
    is_one_off,
    median_month,
    months_before,
    question,
)
from hausbuch.rules.recurring import SeriesMark, recurring
from hausbuch.rules.recurring.judgement import CONFIDENCE, read_output
from hausbuch.rules.recurring.series import (
    SeriesJudged,
    SpendingLine,
    ai_monthly,
    series_held,
)
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.recurring import (
    OneOffStep,
    RecurringInterval,
    SeriesSource,
    SpendingJudgementKind,
    SpendingMarkAnswer,
)

FIXTURE = phase10.load("spending_kind")
ACCOUNT = uuid5(NAMESPACE_URL, "hausbuch:test:spending_kind:account")


def _judged(j: phase10.Judgement | None) -> KindJudged | None:
    if j is None:
        return None
    return KindJudged(SpendingJudgementKind(j.kind), CONFIDENCE[j.confidence])


@pytest.mark.parametrize("case", FIXTURE.one_off_cases, ids=lambda c: c.id)
def test_is_one_off(case: phase10.OneOffKindCase):
    mark = None if case.mark is None else SpendingMarkAnswer(case.mark)
    decision = is_one_off(
        amount=case.payment.amount,
        code=case.payment.code,
        mark=mark,
        in_series=case.series != "none",
        payee_regular=case.payee_mark == "payee_regular",
        judgement=_judged(case.judgement),
        median_month=case.median_month,
    )
    assert (decision.one_off, decision.step) == (case.expect.one_off, OneOffStep(case.expect.step))


@pytest.mark.parametrize("case", FIXTURE.question_cases, ids=lambda c: c.id)
def test_question(case: phase10.QuestionCase):
    """Zu prüfen's question (§7.18 (n) 4): from the decision of is_one_off on the same inputs."""
    judgement = _judged(case.judgement)
    decision = is_one_off(
        amount=case.payment.amount,
        code=case.payment.code,
        mark=None if case.mark is None else SpendingMarkAnswer(case.mark),
        in_series=case.series != "none",
        payee_regular=case.payee_mark == "payee_regular",
        judgement=judgement,
        median_month=case.median_month,
    )
    asked = question(decision, judgement, case.payment.amount)
    assert (None if asked is None else asked.value) == case.expect


def test_the_recurring_codes_are_spending_codes_outside_the_everyday_ones():
    """§7.18 (n) 2: the set holds household spending codes only, none an everyday code (step
    `everyday` decides those first, without a button)."""
    assert RECURRING_CODES and not RECURRING_CODES & EVERYDAY_CODES
    assert all(code.value.startswith("hh_") for code in RECURRING_CODES)


def _lines(case: phase10.AiSeriesCase) -> list[SpendingLine]:
    return [
        SpendingLine(
            allocation_id=uuid5(NAMESPACE_URL, f"{case.id}:allocation:{i}"),
            transaction_id=uuid5(NAMESPACE_URL, f"{case.id}:transaction:{i}"),
            account_id=ACCOUNT,
            account_label="Girokonto",
            booked_on=p.date,
            payee=p.payee or case.payee_key,
            purpose=None,
            category=C.HH_STREAMING,
            amount=-p.amount,
        )
        for i, p in enumerate(case.payments)
    ]


@pytest.mark.parametrize("case", FIXTURE.series_cases, ids=lambda c: c.id)
def test_ai_series(case: phase10.AiSeriesCase):
    lines = _lines(case)
    j = case.judgement
    judged = {
        li.allocation_id: SeriesJudged(
            SpendingJudgementKind(j.kind), CONFIDENCE[j.confidence], j.interval, "Abo"
        )
        for li in lines
    }
    interval = case.answer_interval or j.interval or RecurringInterval.MONTHLY
    answers = ["hidden"] if case.hidden else case.answers
    marks = [SeriesMark(case.payee_key, interval, SpendingMarkAnswer(a)) for a in answers]
    today = case.today or max(p.date for p in case.payments)
    view = recurring(lines, marks, today=today, history_start=None, judged=judged)
    ai = [s for s in [*view.series, *view.hidden] if s.source is SeriesSource.AI]
    held = series_held(lines, marks, judged, today)
    if case.expect is None:
        assert [s for s in view.series if s.source is SeriesSource.AI] == []
        if case.code_series:
            assert [s.source for s in view.series] == [SeriesSource.CODE]
            assert held == {li.allocation_id for li in lines}
        else:
            assert held == frozenset()
        return
    assert len(ai) == 1 and ai[0] in view.series, (view.series, view.hidden)
    series = ai[0]
    assert series.key == case.payee_key
    assert series.interval is case.expect.interval
    assert series.payments == case.expect.payments == len(series.sources)
    assert ai_monthly(series.last_amount, series.interval) == case.expect.monthly
    # the Budget reads a series' monthly as yearly_total ÷ 12 (rules/budget/fixed.py)
    monthly = (series.yearly_total / 12).quantize(Decimal("0.01"))
    assert monthly == case.expect.monthly
    assert series.reason == "Abo"
    if case.expect.state is not None:
        assert series.state is case.expect.state
    assert held == {li.allocation_id for li in lines}


def test_the_ai_series_gives_way_once_the_code_finds_it():
    """After the third monthly debit exactly one series remains, the code's, same key."""
    case = next(c for c in FIXTURE.series_cases if c.id == "the_code_found_the_series")
    lines = _lines(case)
    j = case.judgement
    judged = {
        li.allocation_id: SeriesJudged(
            SpendingJudgementKind(j.kind), CONFIDENCE[j.confidence], j.interval, "Abo"
        )
        for li in lines
    }
    view = recurring(lines, today=date(2026, 11, 3), history_start=None, judged=judged)
    assert [(s.key, s.source) for s in view.series] == [(case.payee_key, SeriesSource.CODE)]
    two = recurring(lines[:2], today=date(2026, 11, 3), history_start=None, judged=judged)
    assert [(s.key, s.source, s.payments) for s in two.series] == [
        (case.payee_key, SeriesSource.AI, 2)
    ]


def test_ja_ein_abo_on_a_membership_keeps_the_shops_purchases_out():
    """§7.18 (f) 3 corrected: „Ja, ein Abo“ on a shop's unsure monthly membership lifts that
    subscription only; the shop's purchase (one_off_purchase, no interval) stays out of it."""
    lines = [
        SpendingLine(
            allocation_id=uuid5(NAMESPACE_URL, f"shop:{i}"),
            transaction_id=uuid5(NAMESPACE_URL, f"shop:tx:{i}"),
            account_id=ACCOUNT,
            account_label="Girokonto",
            booked_on=day,
            payee="VERSANDHAUS",
            purpose=None,
            category=code,
            amount=-amount,
        )
        for i, (day, amount, code) in enumerate(
            [
                (date(2026, 10, 2), Decimal("8.99"), C.HH_STREAMING),
                (date(2026, 10, 20), Decimal("64.00"), C.HH_ELECTRONICS),
            ]
        )
    ]
    membership, purchase = lines
    judged = {
        membership.allocation_id: SeriesJudged(
            SpendingJudgementKind.SUBSCRIPTION,
            CONFIDENCE["medium"],
            RecurringInterval.MONTHLY,
            "Abo",
        ),
        purchase.allocation_id: SeriesJudged(
            SpendingJudgementKind.ONE_OFF_PURCHASE, CONFIDENCE["high"], None, "Kauf"
        ),
    }
    marks = [SeriesMark("VERSANDHAUS", RecurringInterval.MONTHLY, SpendingMarkAnswer.SHOWN)]
    today = date(2026, 10, 25)
    view = recurring(lines, marks, today=today, history_start=None, judged=judged)
    (series,) = [s for s in view.series if s.source is SeriesSource.AI]
    assert series.payments == 1 and series.last_amount == Decimal("8.99")
    assert series_held(lines, marks, judged, today) == {membership.allocation_id}


def test_a_shop_keeps_its_purchases_out_of_its_membership():
    """Only the payments judged subscription are held: a shop's other purchases stay single."""
    base = next(c for c in FIXTURE.series_cases if c.id == "one_debit_the_ai_says_monthly")
    lines = _lines(base)
    purchase = SpendingLine(
        allocation_id=uuid5(NAMESPACE_URL, "shop:purchase"),
        transaction_id=uuid5(NAMESPACE_URL, "shop:purchase:tx"),
        account_id=ACCOUNT,
        account_label="Girokonto",
        booked_on=date(2026, 11, 20),
        payee=base.payee_key,
        purpose=None,
        category=C.HH_ELECTRONICS,
        amount=Decimal("-399.00"),
    )
    judged = {
        lines[0].allocation_id: SeriesJudged(
            SpendingJudgementKind.SUBSCRIPTION,
            Decimal("0.90"),
            RecurringInterval.MONTHLY,
            "Abo",
        ),
        purchase.allocation_id: SeriesJudged(
            SpendingJudgementKind.ONE_OFF_PURCHASE, Decimal("0.90"), None, "Kauf"
        ),
    }
    held = series_held([*lines, purchase], [], judged, date(2026, 11, 20))
    assert held == {lines[0].allocation_id}


def test_everyday_codes_are_the_frontends_six():
    assert {c.value for c in EVERYDAY_CODES} == {
        "hh_supermarket",
        "hh_drugstore",
        "hh_bakery",
        "hh_groceries",
        "hh_fuel",
        "hh_public_transport",
    }


def _month(text: str) -> tuple[int, int]:
    year, month = text.split("-")
    return int(year), int(month)


@pytest.mark.parametrize("case", FIXTURE.median_cases, ids=lambda c: c.id)
def test_median_month(case: phase10.MedianCase):
    per = {_month(k): v for k, v in case.months.items()}
    first = None if case.first_month is None else _month(case.first_month)
    assert median_month(per, case.day, first) == case.expect


def test_the_median_month_reads_the_twelve_months_before():
    """D297's figure: monthly sums over the 12 calendar months before, empty months 0."""
    assert months_before(date(2026, 3, 15))[0] == (2025, 3)
    assert months_before(date(2026, 3, 15))[-1] == (2026, 2)
    rows = [(date(2025, m, 5), C.HH_DENTAL_OPTICAL, Decimal("-20.00")) for m in range(4, 13)]
    rows += [
        (date(2026, 1, 5), C.HH_DENTAL_OPTICAL, Decimal("-60.00")),
        (date(2026, 1, 9), C.HH_DENTAL_OPTICAL, Decimal("10.00")),  # a refund lowers it
        (date(2026, 3, 1), C.HH_DENTAL_OPTICAL, Decimal("-999.00")),  # its own month: out
    ]
    per = code_months(rows)[C.HH_DENTAL_OPTICAL]
    assert per[(2026, 1)] == Decimal("50.00")
    # 2025-03 and 2026-02 empty (0), nine months at 20, one at 50: the median is 20
    assert median_month(per, date(2026, 3, 1), (2025, 1)) == Decimal("20.00")
    # the same window read from a history starting in January 2026: two months, no median
    assert median_month(per, date(2026, 3, 1), (2026, 1)) is None


@pytest.mark.parametrize(
    ("answer", "stored"),
    [
        (
            {
                "kind": "Subscription",
                "interval": "monthly",
                "confidence": "HIGH",
                "reason": "Streamingdienst, Monatsbetrag",
            },
            (SpendingJudgementKind.SUBSCRIPTION, RecurringInterval.MONTHLY, Decimal("0.90")),
        ),
        (
            {
                "kind": "one_off_purchase",
                "interval": "monthly",
                "confidence": "medium",
                "reason": "einmalige Anschaffung (Laptop)",
            },
            (SpendingJudgementKind.ONE_OFF_PURCHASE, None, Decimal("0.60")),
        ),
    ],
)
def test_read_output(answer, stored):
    _, judgement = read_output(json.dumps(answer))
    assert (judgement.kind, judgement.interval, judgement.confidence) == stored


@pytest.mark.parametrize(
    "answer",
    [
        "not json",
        "[]",
        json.dumps({"kind": "subscription", "interval": None, "confidence": "high", "reason": "x"}),
        json.dumps({"kind": "running", "interval": None, "confidence": "high", "reason": " "}),
        json.dumps({"kind": "running", "interval": None, "confidence": "high", "reason": "x" * 81}),
        json.dumps({"kind": "rent", "interval": None, "confidence": "high", "reason": "x"}),
        json.dumps({"kind": "running", "interval": None, "confidence": "sure", "reason": "x"}),
    ],
)
def test_a_refused_output_stores_nothing(answer):
    with pytest.raises(ValueError):
        read_output(answer)
