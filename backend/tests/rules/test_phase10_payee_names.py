"""Every payee has a name (docs/phases/phase-10.md §7.55 3, D660): which name counts for a
joined payee group (a person's over the AI's, the newest of each), a name found by any of the
group's payee keys, the groups without one, one row per name on the Budget, and the AI's
answer read. Pure; invented payees only."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

import pytest

from hausbuch.jobs.payee_names import NAME_MAX, name_input, read_names
from hausbuch.rules.recurring.names import NameRow, Names, same_name
from hausbuch.rules.recurring.series import SpendingLine, payee_group_list, payee_key
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.budget import BudgetFixedPayment
from hausbuch.schemas.health import NameSource
from hausbuch.schemas.recurring import RecurringInterval, RecurringState
from hausbuch.services.payee_names import _joined

T0 = datetime(2026, 12, 1, tzinfo=UTC)
_ID = UUID(int=0)


def _line(
    n: int, day: date, payee: str, code: C = C.HH_STREAMING, purpose: str = ""
) -> SpendingLine:
    return SpendingLine(
        allocation_id=UUID(int=n),
        transaction_id=_ID,
        account_id=_ID,
        account_label="Giro",
        booked_on=day,
        payee=payee,
        purpose=purpose,
        category=code,
        amount=Decimal("-9.99"),
    )


def _groups():
    lines = [
        _line(1, date(2026, 10, 2), "STREAMDIENST MUSTER"),
        _line(2, date(2026, 11, 2), "STREAMDIENST MUSTER BERLIN"),
        _line(3, date(2026, 11, 5), "Cloudspeicher Beispiel", C.HH_CLOUD),
    ]
    return payee_group_list(lines)


def _row(key: str, name: str, source: NameSource, minutes: int = 0) -> NameRow:
    return NameRow(key=key, name=name, source=source, set_at=T0 + timedelta(minutes=minutes))


def test_a_group_holds_every_payee_key_of_its_texts_and_its_newest_text_first():
    groups = _groups()
    assert len(groups) == 2
    stream = next(g for g in groups if g.category is C.HH_STREAMING)
    assert stream.members == {"STREAMDIENST MUSTER", payee_key("STREAMDIENST MUSTER BERLIN", "")}
    assert stream.key in stream.members
    assert stream.texts[0] == ("STREAMDIENST MUSTER BERLIN", "")


def test_a_persons_name_beats_a_newer_ai_name_and_the_newest_of_a_source_counts():
    groups = _groups()
    stream = next(g for g in groups if g.category is C.HH_STREAMING)
    rows = [
        _row(stream.key, "Stream KI", NameSource.AI, 30),
        _row(stream.key, "Mein Stream", NameSource.PERSON, 0),
        _row(stream.key, "Mein Stream neu", NameSource.PERSON, 10),
    ]
    found = Names(groups, rows).of_key(stream.key)
    assert (found.name, found.source) == ("Mein Stream neu", NameSource.PERSON)
    only_ai = Names(groups, rows[:1]).of_key(stream.key)
    assert (only_ai.name, only_ai.source) == ("Stream KI", NameSource.AI)


def test_a_name_is_found_by_any_member_key_and_a_stale_key_names_nothing():
    groups = _groups()
    stream = next(g for g in groups if g.category is C.HH_STREAMING)
    other = next(k for k in stream.members if k != stream.key)
    names = Names(
        groups, [_row(other, "Stream", NameSource.PERSON), _row("GONE", "X", NameSource.AI)]
    )
    assert names.of_key(stream.key).name == "Stream"
    assert names.of_text("STREAMDIENST MUSTER", None).name == "Stream"
    assert names.of_key("GONE") is None and names.of_key(None) is None
    assert [g.category for g in names.unnamed()] == [C.HH_CLOUD]


def test_one_name_one_row_with_case_ignored_and_the_sums_served():
    assert same_name(" Netflix ") == same_name("NETFLIX")

    def fixed(n: int, monthly: str, name: str | None, label: str) -> BudgetFixedPayment:
        return BudgetFixedPayment(
            key=UUID(int=n),
            label=label,
            category=C.HH_STREAMING,
            interval=RecurringInterval.MONTHLY,
            state=RecurringState.ACTIVE,
            monthly=Decimal(monthly),
            mean=Decimal(monthly),
            name=name,
            name_source=None if name is None else NameSource.PERSON,
        )

    rows = _joined(
        [
            fixed(1, "9.99", "Netflix", "NETFLIX INTERNATIONAL"),
            fixed(2, "30.00", None, "Telekom"),
            fixed(3, "4.99", "NETFLIX", "PAYPAL NETFLIX"),
        ]
    )
    assert [(r.name, r.keys, r.monthly) for r in rows] == [
        ("Telekom", [UUID(int=2)], Decimal("30.00")),
        ("Netflix", [UUID(int=1), UUID(int=3)], Decimal("14.98")),
    ]
    assert rows[0].name_source is None and rows[1].name_source is NameSource.PERSON


def test_the_ai_is_sent_the_texts_and_its_names_are_read_trimmed_and_checked():
    groups = _groups()
    sent = name_input(groups)
    assert [p["id"] for p in sent["payees"]] == [1, 2]
    assert sent["payees"][0]["texts"][0]["counterparty_name"]
    answer = (
        '{"names": [{"id": 1, "name": "  Streamdienst "}, {"id": 2, "name": null},'
        f' {{"id": 3, "name": "Zu viel"}}, {{"id": 1, "name": "Zweimal"}},'
        f' {{"id": 2, "name": "{"x" * (NAME_MAX + 1)}"}}]}}'
    )
    assert read_names(answer, 2) == {1: "Streamdienst"}
    with pytest.raises(ValueError):
        read_names("kein JSON", 2)
