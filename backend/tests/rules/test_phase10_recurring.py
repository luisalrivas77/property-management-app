"""rules/recurring against tests/fixtures/phase10/recurring.yaml and one_off_marks.yaml
(docs/phases/phase-10.md §7.9 (b), (c); D296, D297). The candidate search of D297 went with
§7.12 (b), D307; what a mark changes is still tested here."""

from datetime import date, timedelta
from decimal import Decimal

import fixture_models_phase10 as phase10
import pytest

from hausbuch.rules.budget import budget as B
from hausbuch.rules.budget.differences import compared_by_group, compared_rows
from hausbuch.rules.health.month import cashflow_rows, household_month
from hausbuch.rules.household.cashflow import month_cashflow
from hausbuch.rules.matching import payee, payee_key, same_payee
from hausbuch.rules.plan import spending as SP
from hausbuch.rules.plan.surplus import mean_cent
from hausbuch.rules.recurring import (
    SeriesMark,
    newest_allocation_marks,
    one_off_ids,
    recurring,
)
from hausbuch.rules.recurring.series import (
    PayeeAnswer,
    SeriesJudged,
    _related,
    payee_groups,
    series_groups,
    series_held,
)
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.budget import BudgetTargets
from hausbuch.schemas.health import MonthLine
from hausbuch.schemas.household import HouseholdGroup
from hausbuch.schemas.recurring import (
    RecurringInterval,
    RecurringState,
    SeriesSource,
    SpendingJudgementKind,
    SpendingMarkAnswer,
)

RECURRING = phase10.load("recurring").cases
ONE_OFF = phase10.load("one_off_marks").cases


def _row(series) -> dict:
    return {
        "key": series.key,
        "interval": series.interval,
        "state": series.state,
        "last_amount": series.last_amount,
        "yearly_total": series.yearly_total,
        "change": series.change,
        "since": series.since,
        "payments": series.payments,
        "not_subscription": bool(series.not_subscription),
    }


def _rows(rows) -> list[dict]:
    return sorted((_row(r) for r in rows), key=lambda r: (r["key"], r["interval"].value))


@pytest.mark.parametrize("case", RECURRING, ids=lambda c: c.id)
def test_recurring(case: phase10.RecurringCase):
    view = recurring(
        phase10.spending_lines(case.lines, case.id),
        [SeriesMark(m.key, m.interval, m.answer, m.given_on) for m in case.marks],
        today=case.today,
        history_start=case.history_start,
        accounts_through=phase10.accounts_through(case.accounts_through, case.id),
    )
    assert view.yearly_detectable is case.expect.yearly_detectable
    assert _rows(view.series) == _rows(case.expect.series)
    assert _rows(view.hidden) == _rows(case.expect.hidden)
    for series in [*view.series, *view.hidden]:
        assert series.payments == len(series.sources) == len(series.lines)
        assert sum(li.amount for li in series.lines) > 0


def test_price_changes_come_first_and_totals_count_active_series():
    case = next(c for c in RECURRING if c.id == "monthly_price_changes")
    view = recurring(
        phase10.spending_lines(case.lines, case.id),
        today=case.today,
        history_start=case.history_start,
    )
    # D653 amended 12 Dec 2026: McFit's single rise on the cadence is a change at once
    assert [s.change is not None for s in view.series] == [True, True, True]
    assert view.count == 3
    assert view.yearly_total == Decimal("191.88") + Decimal("478.80") + Decimal("1008.00")


def test_a_maybe_ended_series_is_not_counted():
    case = next(c for c in RECURRING if c.id == "stopped")
    view = recurring(
        phase10.spending_lines(case.lines, case.id),
        today=case.today,
        history_start=case.history_start,
        accounts_through=phase10.accounts_through(case.accounts_through, case.id),
    )
    assert [s.state for s in view.series] == [RecurringState.MAYBE_ENDED]
    assert view.count == 0 and view.yearly_total == 0


def test_a_rise_beyond_the_band_stays_a_price_change():
    """D296: every amount within 25 % of the median „apart from a price change“."""
    rows = [
        phase10.SpendingLineIn(
            id=f"X_{m:02d}",
            date=date(2026, m, 5),
            payee="Fitness Studio GmbH",
            category="hh_sport",
            amount=Decimal("-20.00") if m < 9 else Decimal("-30.00"),
        )
        for m in range(1, 12)
    ]
    view = recurring(
        phase10.spending_lines(rows, "rise"), today=date(2026, 11, 24), history_start=None
    )
    (series,) = view.series
    assert series.interval is RecurringInterval.MONTHLY
    assert (series.change, series.since, series.payments) == (Decimal("10.00"), "2026-09", 11)
    # §7.27 (c), D380: the amount before the change, for the fixed payment's panel
    assert (series.before, series.last_amount) == (Decimal("20.00"), Decimal("30.00"))
    assert view.yearly_detectable is False


def _reference_groups(lines) -> set[frozenset]:
    """payee_groups as first written: every pair of spellings through same_payee on the lines
    themselves (the speed-up compares their words read once; the groups must not change)."""
    by_words: dict = {}
    first: dict = {}
    for line in lines:
        words = payee(line.payee, line.purpose).words
        if words:
            by_words.setdefault(words, []).append(line)
            first.setdefault(words, line)
    keys = list(by_words)
    parent = list(range(len(keys)))

    def root(i: int) -> int:
        while parent[i] != i:
            i = parent[i]
        return i

    for i in range(len(keys)):
        for j in range(i + 1, len(keys)):
            la, lb = first[keys[i]], first[keys[j]]
            if root(i) != root(j) and same_payee(la.payee, lb.payee, la.purpose, lb.purpose):
                parent[root(j)] = root(i)
    groups: dict = {}
    for i, words in enumerate(keys):
        groups.setdefault(root(i), set()).update(li.allocation_id for li in by_words[words])
    return {frozenset(g) for g in groups.values()}


def test_payee_groups_equal_same_payee_pairwise():
    names = [
        ("PayPal Europe S.a.r.l. et Cie S.C.A", "PP.1 . Spotify AB, Ihr Einkauf bei Spotify AB"),
        ("PayPal Europe S.a.r.l. et Cie S.C.A", "PP.2 . DisneyPlus, Ihr Einkauf bei DisneyPlus"),
        ("PayPal Europe S.a.r.l. et Cie S.C.A", None),
        ("SPOTIFY P1A2B3", None),
        ("Spotify AB", None),
        ("DisneyPlus - PayPal", None),
        ("KAUFLAND DUESSELDORF 1234", None),
        ("Kaufland", None),
        ("ALDI TALK", None),
        ("ALDI SUED", None),
        ("ALDI", None),
        ("BOOKINGCOMB BO MARKTPLEIN", None),
        ("BOOKING BOOKIN MARKTPLEIN", None),
        ("PENNY MARKT DUESSELDORF", None),
        ("PENNYLANE PUB DUESSELDORF", None),
        ("HOTEL AT BOOKING AMSTERDAM", None),
        ("HOTEL AT BOOKING ROME", None),
        ("VOLKSWAGEN AUTOVERSICHERUNG AG", None),
        ("VOLKSWAGEN AUTOVERS AG", None),
        ("WWW.DAZN.COM Huidekoper", None),
        ("DAZN Limited", None),
        ("12345", None),
        ("", None),
    ]
    rows = [
        phase10.SpendingLineIn(
            id=f"P_{i:02d}_{k}",
            date=date(2026, 1 + k, 3),
            payee=name or " ",
            purpose=purpose,
            category="hh_streaming",
            amount=Decimal("-9.99"),
        )
        for i, (name, purpose) in enumerate(names)
        for k in range(2)
    ]
    for case in RECURRING:
        rows += case.lines
    lines = phase10.spending_lines(rows, "groups")
    got = {frozenset(li.allocation_id for li in g) for g in payee_groups(lines)}
    assert got == _reference_groups(lines)


def test_related_equals_every_first_word_tested():
    """§7.32 (c), D414: _related by prefixes and a sorted run finds what testing every first
    word both ways found (its first form), the empty word and non-ASCII words included."""
    import random

    rng = random.Random(7)
    alphabet = ["a", "b", "ab", "ä", "ß", "1", ""]
    for _ in range(200):
        keys = list(
            dict.fromkeys(
                tuple("".join(rng.choice(alphabet) for _ in range(rng.randint(0, 4))) for _ in "xy")
                for _ in range(rng.randint(1, 30))
            )
        )
        firsts: dict[str, list[int]] = {}
        for i, words in enumerate(keys):
            firsts.setdefault(words[0], []).append(i)
        for i in range(len(keys)):
            first = keys[i][0]
            expected = sorted(
                {
                    j
                    for word, indices in firsts.items()
                    if word.startswith(first) or first.startswith(word)
                    for j in indices
                    if j > i
                }
            )
            assert _related(keys, i, firsts) == expected


def _window(today: date) -> list[str]:
    """The fixture's closed window: every ended month of 2026 before today's, at most 12."""
    months = [f"2026-{m:02d}" for m in range(1, today.month)] if today.year == 2026 else []
    return months[-12:]


def test_newest_answer_counts():
    a = phase10.fixture_id("A")
    answers = newest_allocation_marks(
        [(a, SpendingMarkAnswer.ONE_OFF), (a, SpendingMarkAnswer.REGULAR)]
    )
    assert answers == {a: SpendingMarkAnswer.REGULAR}


# --- What a one-off mark changes (§7.9 (c) 2, Q-O183 (a)) -------------------------------------


def _months(case: phase10.OneOffCase):
    """The window's household months with the case's marks, their lines and the marked ids,
    through the production functions (month_cashflow, household_month), as services.health
    reads them."""
    marked = one_off_ids(
        newest_allocation_marks((phase10.fixture_id(m.allocation), m.answer) for m in case.marks)
    )
    months, lines = [], []
    for month in _window(case.today):
        rows = [
            MonthLine(allocation_id=phase10.fixture_id(r.id), category=r.category, amount=r.amount)
            for r in case.lines
            if f"{r.date.year:04d}-{r.date.month:02d}" == month
        ]
        cashflow = month_cashflow(month, cashflow_rows(rows), saved=Decimal("0.00"))
        months.append((cashflow, household_month(cashflow, lines=rows, one_off_ids=marked)))
        lines.append(rows)
    return months, lines, marked


FIGURE_CASES = [c for c in ONE_OFF if c.expect.months]


@pytest.mark.parametrize("case", FIGURE_CASES, ids=lambda c: c.id)
def test_a_one_off_mark_moves_the_payment(case: phase10.OneOffCase):
    months, lines, marked = _months(case)
    by_month = {hm.month: hm for _, hm in months}
    for want in case.expect.months:
        got = by_month[want.month]
        assert (got.private_spending, got.one_off_spending, got.regular_spending) == (
            want.private_spending,
            want.one_off_spending,
            want.regular_spending,
        )
    regular = [hm.regular_spending for _, hm in months]
    assert mean_cent(regular) == case.expect.mean_regular_spending

    per_code = [
        SP.month_spending(cf, rows, marked) for (cf, _), rows in zip(months, lines, strict=True)
    ]
    for (_, hm), codes in zip(months, per_code, strict=True):
        assert sum(codes.values(), Decimal("0.00")) == hm.regular_spending
    means = SP.code_means(per_code)
    for code, want in case.expect.code_means.items():
        assert means.get(code, Decimal("0.00")) == want

    view = B.budget(
        [hm for _, hm in months],
        lines,
        {},
        BudgetTargets(),
        as_of=case.today,
        one_off_ids=marked,
    )
    one_off = {m.month: m.one_off for m in view.months}
    for month, want in case.expect.budget_one_off.items():
        assert one_off[month] == want
    for m, (_, hm) in zip(view.months, months, strict=True):
        assert m.one_off == hm.one_off_spending
        assert m.need + m.want + m.uncategorized == hm.regular_spending


def test_without_marks_nothing_moves():
    """The default argument: every phase 9 and 10 figure as before (§7.9 (c) 2)."""
    case = next(c for c in ONE_OFF if c.id == "no_marks")
    months, lines, marked = _months(case)
    assert marked == frozenset()
    for (cf, hm), rows in zip(months, lines, strict=True):
        assert household_month(cf, lines=rows) == hm
        assert SP.month_spending(cf) == SP.month_spending(cf, rows, marked)


def test_a_marked_payment_leaves_the_differences():
    case = next(c for c in ONE_OFF if c.id == "both_marked")
    _, lines, marked = _months(case)
    october = lines[-1]
    plain = compared_by_group(compared_rows(october))
    moved = compared_by_group(compared_rows(october, marked))
    gone = plain[HouseholdGroup.MOBILITY] - moved.get(HouseholdGroup.MOBILITY, Decimal("0"))
    assert gone == Decimal("870.00")


def test_a_mark_on_a_refund_a_one_off_code_or_a_purchase_cost_moves_nothing():
    car = MonthLine(
        allocation_id=phase10.fixture_id("CAR"),
        category=AllocationCategory.HH_CAR_PURCHASE,
        amount=Decimal("-8500.00"),
    )
    refund = MonthLine(
        allocation_id=phase10.fixture_id("REF"),
        category=AllocationCategory.HH_REFUND,
        amount=Decimal("30.00"),
    )
    notary = MonthLine(  # D234: invested, not spent
        allocation_id=phase10.fixture_id("NOTARY"),
        category=AllocationCategory.HH_PROPERTY_COST,
        amount=Decimal("-4200.00"),
        purchase_cost=True,
    )
    shop = MonthLine(
        allocation_id=phase10.fixture_id("SHOP"),
        category=AllocationCategory.HH_SUPERMARKET,
        amount=Decimal("-100.00"),
    )
    rows = [car, refund, notary, shop]
    cashflow = month_cashflow("2026-03", cashflow_rows(rows), saved=Decimal("0.00"))
    plain = household_month(cashflow, lines=rows)
    marked = {car.allocation_id, refund.allocation_id, notary.allocation_id}
    assert household_month(cashflow, lines=rows, one_off_ids=marked) == plain
    assert SP.month_spending(cashflow, rows, marked) == SP.month_spending(cashflow)


def _line(key: str, code: AllocationCategory, amount: str) -> MonthLine:
    return MonthLine(allocation_id=phase10.fixture_id(key), category=code, amount=Decimal(amount))


@pytest.mark.parametrize(
    "refund_code",
    [AllocationCategory.HH_SUPERMARKET, AllocationCategory.HH_GROCERIES],
    ids=["code_nets_to_zero", "group_nets_to_zero_across_two_codes"],
)
def test_a_marked_payment_whose_code_or_group_nets_to_zero(refund_code):
    """month_cashflow drops a code, and a group, that nets to 0 in a month (a purchase and its
    refund); the marked purchase still leaves regular spending in month_spending as in
    household_month, so the means sum to it and play holds (review of PR #590)."""
    salary = _line("PAY", AllocationCategory.HH_SALARY, "3000.00")
    usual = _line("USUAL", AllocationCategory.HH_SUPERMARKET, "-200.00")
    bought = _line("BUY", AllocationCategory.HH_SUPERMARKET, "-600.00")
    refunded = _line("BACK", refund_code, "600.00")
    marked = frozenset({bought.allocation_id})
    lines_by_month = {
        "2027-01": [salary, usual],
        "2027-02": [salary, usual],
        "2027-03": [salary, bought, refunded],
    }
    window, spending = [], []
    for month, rows in lines_by_month.items():
        cashflow = month_cashflow(month, cashflow_rows(rows), saved=Decimal("0.00"))
        hm = household_month(cashflow, lines=rows, one_off_ids=marked)
        by_code = SP.month_spending(cashflow, rows, marked)
        assert sum(by_code.values(), Decimal("0.00")) == hm.regular_spending
        window.append(hm)
        spending.append(by_code)
    march_cashflow = month_cashflow(
        "2027-03", cashflow_rows(lines_by_month["2027-03"]), saved=Decimal("0.00")
    )
    assert HouseholdGroup.GROCERIES not in march_cashflow.spending_by_group
    march = window[-1]
    assert (march.one_off_spending, march.regular_spending) == (
        Decimal("600.00"),
        Decimal("-600.00"),
    )
    SP.play(window, spending, [], [], 3)  # the invariant holds, nothing raised


def _case_view(case_id: str):
    case = next(c for c in RECURRING if c.id == case_id)
    lines = phase10.spending_lines(case.lines, case.id)
    view = recurring(lines, today=case.today, history_start=case.history_start)
    return lines, view


def test_one_payee_in_another_text_changes_no_booking_match():
    """§7.51 point 2, D652: only the series join the PDF statement's text; rules.matching's
    same_payee (booking proposals, learned rules) still reads two payees."""
    case = next(c for c in RECURRING if c.id == "paypal_pdf_text_one_series")
    csv = next(li for li in case.lines if li.id == "MSP_04")
    pdf = next(li for li in case.lines if li.id == "MSD_13")
    assert not same_payee(csv.payee, pdf.payee, csv.purpose, pdf.purpose)
    lines, view = _case_view("paypal_pdf_text_one_series")
    microsoft = next(s for s in view.series if s.key == "MICROSOFT")
    # the 99,99 purchase is no payment of the series; the label prints the word whole
    assert phase10.fixture_id("MSD_12") not in microsoft.sources
    assert phase10.fixture_id("MSD_13") in microsoft.sources
    assert microsoft.label == "Microsoft Payments"
    disney = next(s for s in view.series if s.key == "DISNEYPLUS")
    assert disney.label == "DisneyPlus"
    assert len(payee_groups(lines)) > len(series_groups(lines))


def test_an_upgrade_charge_off_the_cadence_is_no_series_payment():
    """D653: the 121,33 charge 4 days after the regular 107,10 stays out of the series."""
    _, view = _case_view("card_text_changed_upgrade_charge_left_out")
    (series,) = view.series
    assert phase10.fixture_id("CLD_10") not in series.sources
    assert series.lines[-1].booked_on == date(2026, 11, 12)
    _, later = _case_view("upgrade_then_new_price")
    (series,) = later.series
    assert phase10.fixture_id("CLD_10") not in series.sources
    assert series.before == Decimal("107.10")


def _monthly(prefix: str, payee_text: str, days: list[date], amount: str):
    return [
        phase10.SpendingLineIn(
            id=f"{prefix}_{i:02d}",
            date=day,
            payee=payee_text,
            category="hh_streaming",
            amount=Decimal(amount),
        )
        for i, day in enumerate(days)
    ]


def test_a_payee_paid_more_often_than_once_off_the_cadence_is_no_series():
    """D653 leaves at most one payment out: a payee paid every two weeks is still none."""
    days = [date(2026, 1, 2) + timedelta(days=14 * i) for i in range(20)]
    rows = _monthly("BIW", "Reinigung Blitz GmbH", days, "-60.00")
    view = recurring(
        phase10.spending_lines(rows, "biweekly"), today=date(2026, 10, 20), history_start=None
    )
    assert view.series == []


def test_a_charge_soon_after_at_another_amount_keeps_the_old_amount():
    """D653: a one-time charge within the band 5 days after the regular one, the old amount
    arriving again afterwards: the series reads the regular amount and holds every one."""
    days = [date(2026, m, 4) for m in range(1, 12)]
    rows = _monthly("GP", "Spieldienst AB", days, "-14.99")
    rows += _monthly("GPX", "Spieldienst AB", [date(2026, 9, 9)], "-16.99")
    view = recurring(
        phase10.spending_lines(rows, "extra"), today=date(2026, 11, 20), history_start=None
    )
    (series,) = view.series
    assert (series.last_amount, series.change, series.payments) == (Decimal("14.99"), None, 11)


def test_a_leading_word_of_eight_capitals_is_no_code_without_its_other_text():
    """D652: „KAUFLAND DUESSELDORF“ is not joined to „DUESSELDORF …“ unless that text, after
    dropping the first word, is another text of the data; a code before one is."""
    rows = _monthly("KL", "KAUFLAND DUESSELDORF", [date(2026, m, 3) for m in (1, 2)], "-40.00")
    rows += _monthly("DU", "STADTWERKE DUESSELDORF", [date(2026, m, 5) for m in (1, 2)], "-40.00")
    rows += _monthly("RF", "XQ7PLMZT RADIOFUNK* PLUS 12 Main St", [date(2026, 3, 1)], "-5.00")
    rows += _monthly("RP", "RADIOFUNK* PLUS 99 Other St", [date(2026, 4, 1)], "-5.00")
    lines = phase10.spending_lines(rows, "codes")
    joined = [
        {li.payee for g in groups for li in g} for groups in series_groups(lines) if len(groups) > 1
    ]
    assert joined == [{"XQ7PLMZT RADIOFUNK* PLUS 12 Main St", "RADIOFUNK* PLUS 99 Other St"}]


def test_the_upgrade_charge_is_no_ai_series_either():
    """D653: the AI judging the left-out upgrade charge a monthly subscription makes no second
    series beside the code's (Luis's two Claude series, 12 Dec 2026)."""
    case = next(c for c in RECURRING if c.id == "card_text_changed_upgrade_charge_left_out")
    lines = phase10.spending_lines(case.lines, case.id)
    charge = phase10.fixture_id("CLD_10")
    judged = {
        charge: SeriesJudged(
            SpendingJudgementKind.SUBSCRIPTION, Decimal("1.00"), RecurringInterval.MONTHLY, "Abo"
        )
    }
    view = recurring(lines, today=case.today, history_start=case.history_start, judged=judged)
    assert [(s.key, s.source) for s in view.series] == [("ANTHROPIC CLAUDE SUB", SeriesSource.CODE)]
    assert charge not in series_held(lines, [], judged, case.today)


def test_an_abo_on_the_changed_text_makes_no_second_series():
    """D652: a person's „Abo“ on the card's new text is the joined payee's, whose code series
    stands, so no `mark` series beside it; the covered payment is still held."""
    case = next(c for c in RECURRING if c.id == "card_text_changed_upgrade_charge_left_out")
    lines = phase10.spending_lines(case.lines, case.id)
    new = next(li for li in case.lines if li.id == "CLD_10")
    abo = [PayeeAnswer(payee_key(new.payee, new.purpose), SpendingMarkAnswer.PAYEE_SUBSCRIPTION)]
    view = recurring(lines, today=case.today, history_start=case.history_start, payees=abo)
    assert [(s.key, s.source) for s in view.series] == [("ANTHROPIC CLAUDE SUB", SeriesSource.CODE)]
    assert phase10.fixture_id("CLD_10") in series_held(lines, [], {}, case.today, abo)


def test_a_joined_series_is_never_keyed_by_a_piece_of_a_card_code():
    """D652: „PCAR5G9J MUSIKBOX …“ reads as the payee PCAR in rules.matching; joined to
    „MUSIKBOX …“, the series keeps the merchant's key."""
    days = [date(2026, m, 6) for m in range(1, 12)]
    rows = _monthly("MB", "MUSIKBOX STREAMING", days[:6], "-9.99")
    rows += _monthly("MC", "PCAR5G9J MUSIKBOX STREAMING 4 Dock Road", days[6:], "-9.99")
    view = recurring(
        phase10.spending_lines(rows, "piece"), today=date(2026, 11, 20), history_start=None
    )
    assert [(s.key, s.payments) for s in view.series] == [("MUSIKBOX STREAMING", 11)]


def test_a_single_fall_still_needs_two():
    """D653 amended: only a rise is a change at once; one lower payment is not yet one."""
    days = [date(2026, m, 5) for m in range(1, 12)]
    rows = _monthly("FL", "Sportverein Beispiel e.V.", days[:10], "-40.00")
    rows += _monthly("FX", "Sportverein Beispiel e.V.", days[10:], "-35.00")
    view = recurring(
        phase10.spending_lines(rows, "fall"), today=date(2026, 11, 20), history_start=None
    )
    (series,) = view.series
    assert (series.last_amount, series.change, series.payments) == (Decimal("35.00"), None, 11)


def test_a_payment_off_the_cadence_bridges_no_gap():
    """D653 amended: a payment outside the band bridges a missed month only on the cadence;
    one 16 days after the previous payment (the 99,99 purchase) does not."""
    days = [date(2026, m, 4) for m in range(1, 11)] + [date(2026, 12, 4)]
    rows = _monthly("GB", "Spieldienst AB", days, "-14.99")
    rows += _monthly("GBX", "Spieldienst AB", [date(2026, 10, 20)], "-99.99")
    view = recurring(
        phase10.spending_lines(rows, "nobridge"), today=date(2026, 12, 10), history_start=None
    )
    assert view.series == []
    rows = _monthly("GB", "Spieldienst AB", days, "-14.99")
    rows += _monthly("GBX", "Spieldienst AB", [date(2026, 11, 4)], "-99.99")
    view = recurring(
        phase10.spending_lines(rows, "bridge"), today=date(2026, 12, 10), history_start=None
    )
    (series,) = view.series
    assert (series.last_amount, series.change, series.payments) == (Decimal("14.99"), None, 11)


def test_catchup_pair_continues_next_month_and_handles_same_day_double_debit():
    """After a missed-month catch-up pair (Oct 23 -> Dec 22 -> Dec 29), the regular January
    installment keeps the series active; a same-day double debit works the same way."""
    eprimo_days = [
        date(2026, 4, 23),
        date(2026, 5, 26),
        date(2026, 6, 23),
        date(2026, 7, 23),
        date(2026, 8, 25),
        date(2026, 9, 23),
        date(2026, 10, 23),
        date(2026, 12, 22),
        date(2026, 12, 29),
        date(2027, 1, 25),
    ]
    rows = _monthly("EP", "Stromwerk Beispiel GmbH", eprimo_days, "-84.00")
    view = recurring(
        phase10.spending_lines(rows, "eprimo_jan"), today=date(2027, 1, 29), history_start=None
    )
    (series,) = view.series
    assert (series.state, series.last_amount, series.payments) == (
        RecurringState.ACTIVE,
        Decimal("84.00"),
        10,
    )
    assert series.last_on == date(2027, 1, 25)

    same_day = [
        date(2026, 4, 23),
        date(2026, 5, 23),
        date(2026, 6, 23),
        date(2026, 8, 23),
        date(2026, 8, 23),
    ]
    rows_sd = _monthly("SD", "Gaswerk Beispiel GmbH", same_day, "-70.00")
    view_sd = recurring(
        phase10.spending_lines(rows_sd, "same_day"), today=date(2026, 8, 29), history_start=None
    )
    (series_sd,) = view_sd.series
    assert (series_sd.state, series_sd.last_amount, series_sd.payments) == (
        RecurringState.ACTIVE,
        Decimal("70.00"),
        5,
    )


def test_catchup_pair_rejects_irregular_shopping_and_multiple_skips():
    """Guardrails: two catch-up pairs, a bare 60-day gap without twin, too few regular gaps,
    or a 3-month gap must still NOT form a monthly series."""
    two_pairs = [
        date(2026, 1, 10),
        date(2026, 2, 10),
        date(2026, 3, 10),
        date(2026, 5, 10),
        date(2026, 5, 15),
        date(2026, 6, 15),
        date(2026, 8, 15),
        date(2026, 8, 20),
    ]
    assert (
        recurring(
            phase10.spending_lines(
                _monthly("TP", "Irregular Shop GmbH", two_pairs, "-40.00"), "tp"
            ),
            today=date(2026, 8, 25),
            history_start=None,
        ).series
        == []
    )

    bare_gap = [
        date(2026, 4, 23),
        date(2026, 5, 26),
        date(2026, 6, 23),
        date(2026, 7, 23),
        date(2026, 9, 22),
    ]
    assert (
        recurring(
            phase10.spending_lines(_monthly("BG", "Skip Only GmbH", bare_gap, "-84.00"), "bg"),
            today=date(2026, 9, 29),
            history_start=None,
        ).series
        == []
    )

    too_short = [date(2026, 1, 10), date(2026, 2, 10), date(2026, 4, 10), date(2026, 4, 15)]
    assert (
        recurring(
            phase10.spending_lines(_monthly("TS", "Short Shop GmbH", too_short, "-30.00"), "ts"),
            today=date(2026, 4, 20),
            history_start=None,
        ).series
        == []
    )

    three_months = [
        date(2026, 1, 10),
        date(2026, 2, 10),
        date(2026, 3, 10),
        date(2026, 6, 10),
        date(2026, 6, 15),
    ]
    assert (
        recurring(
            phase10.spending_lines(
                _monthly("TM", "Restarted Sub GmbH", three_months, "-20.00"), "tm"
            ),
            today=date(2026, 6, 20),
            history_start=None,
        ).series
        == []
    )

    # 3-payment burst around a catch-up pair (Dec 22, Dec 29, Jan 05) -> rejected, not dropped
    burst = [
        date(2026, 4, 23),
        date(2026, 5, 26),
        date(2026, 6, 23),
        date(2026, 7, 23),
        date(2026, 8, 25),
        date(2026, 9, 23),
        date(2026, 10, 23),
        date(2026, 12, 22),
        date(2026, 12, 29),
        date(2027, 1, 5),
    ]
    assert (
        recurring(
            phase10.spending_lines(_monthly("BR", "Burst Shop GmbH", burst, "-84.00"), "br"),
            today=date(2027, 1, 10),
            history_start=None,
        ).series
        == []
    )

    # Same-day triple debit -> rejected
    triple = [
        date(2026, 1, 1),
        date(2026, 1, 31),
        date(2026, 3, 2),
        date(2026, 5, 1),
        date(2026, 5, 1),
        date(2026, 5, 1),
    ]
    assert (
        recurring(
            phase10.spending_lines(_monthly("TR", "Triple Debit GmbH", triple, "-30.00"), "tr"),
            today=date(2026, 5, 10),
            history_start=None,
        ).series
        == []
    )


def test_catchup_pair_post_twin_returns_to_regular_billing_day_and_bridge_keeps_d653_drop():
    """Post-twin payment returning to the usual billing day (Jan 22 = 24d after Dec 29, 31d
    after Dec 22) stays in the series and continues into February; an out-of-band bridge inside
    a 50-70d gap still allows a D653 off-cadence charge right after the post-bridge payment."""
    days = [
        date(2026, 4, 23),
        date(2026, 5, 26),
        date(2026, 6, 23),
        date(2026, 7, 23),
        date(2026, 8, 25),
        date(2026, 9, 23),
        date(2026, 10, 23),
        date(2026, 12, 22),
        date(2026, 12, 29),
        date(2027, 1, 22),
    ]
    rows = _monthly("EJ", "Stromwerk Beispiel GmbH", days, "-84.00")
    view_jan = recurring(
        phase10.spending_lines(rows, "ej_jan"), today=date(2027, 1, 29), history_start=None
    )
    (series_jan,) = view_jan.series
    assert (series_jan.state, series_jan.last_on, series_jan.payments) == (
        RecurringState.ACTIVE,
        date(2027, 1, 22),
        10,
    )

    rows_feb = _monthly("EF", "Stromwerk Beispiel GmbH", [*days, date(2027, 2, 23)], "-84.00")
    view_feb = recurring(
        phase10.spending_lines(rows_feb, "ef_feb"), today=date(2027, 2, 26), history_start=None
    )
    (series_feb,) = view_feb.series
    assert (series_feb.state, series_feb.last_on, series_feb.payments) == (
        RecurringState.ACTIVE,
        date(2027, 2, 23),
        11,
    )

    # Bridged 60-day gap + D653 off-cadence charge 5 days later -> off-cadence dropped, series kept
    base = date(2026, 1, 1)
    bridged_rows = [
        phase10.SpendingLineIn(
            id="BR_1",
            date=base,
            payee="Bridge Sub GmbH",
            category="hh_software",
            amount=Decimal("-30.00"),
        ),
        phase10.SpendingLineIn(
            id="BR_2",
            date=base + timedelta(days=30),
            payee="Bridge Sub GmbH",
            category="hh_software",
            amount=Decimal("-30.00"),
        ),
        phase10.SpendingLineIn(
            id="BR_3",
            date=base + timedelta(days=60),
            payee="Bridge Sub GmbH",
            category="hh_software",
            amount=Decimal("-30.00"),
        ),
        phase10.SpendingLineIn(
            id="BR_4",
            date=base + timedelta(days=90),
            payee="Bridge Sub GmbH",
            category="hh_software",
            amount=Decimal("-50.00"),
        ),
        phase10.SpendingLineIn(
            id="BR_5",
            date=base + timedelta(days=120),
            payee="Bridge Sub GmbH",
            category="hh_software",
            amount=Decimal("-30.00"),
        ),
        phase10.SpendingLineIn(
            id="BR_6",
            date=base + timedelta(days=125),
            payee="Bridge Sub GmbH",
            category="hh_software",
            amount=Decimal("-30.00"),
        ),
        phase10.SpendingLineIn(
            id="BR_7",
            date=base + timedelta(days=150),
            payee="Bridge Sub GmbH",
            category="hh_software",
            amount=Decimal("-30.00"),
        ),
    ]
    view_br = recurring(
        phase10.spending_lines(bridged_rows, "br_d653"),
        today=base + timedelta(days=160),
        history_start=None,
    )
    (series_br,) = view_br.series
    assert (series_br.state, series_br.last_amount, series_br.payments) == (
        RecurringState.ACTIVE,
        Decimal("30.00"),
        5,
    )
