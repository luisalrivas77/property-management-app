"""services.statement_periods (phase 10 §7.50 3, D650) without a database: a database error
while reading an original raises (the job fails and rolls back), any other failure is counted
as an unreadable original."""

from datetime import UTC, date, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from sqlalchemy.exc import OperationalError

from hausbuch.services import statement_periods
from hausbuch.services.statement_periods import PeriodsFilled, fill_statement_periods


class _Rows:
    def __init__(self, rows) -> None:
        self._rows = rows

    def all(self):
        return self._rows


class _Conn:
    """Answers the one select with a card import stored before 0072; refuses any write."""

    def __init__(self) -> None:
        self.calls = 0

    def execute(self, statement):  # noqa: ANN001
        self.calls += 1
        assert self.calls == 1, "nothing is written"
        return _Rows([(uuid4(), uuid4(), date(2026, 11, 18))])


def _ctx():
    return SimpleNamespace(conn=_Conn(), now=datetime(2026, 12, 12, tzinfo=UTC))


def test_a_database_error_reading_an_original_raises(monkeypatch):
    def broken(conn, store, document_id):  # noqa: ANN001, ARG001
        raise OperationalError("SELECT document", {}, Exception("connection lost"))

    monkeypatch.setattr(statement_periods, "read_original", broken)
    with pytest.raises(OperationalError):
        fill_statement_periods(_ctx(), store=None)


def test_a_missing_original_is_counted_unreadable(monkeypatch):
    def missing(conn, store, document_id):  # noqa: ANN001, ARG001
        raise FileNotFoundError("blob")

    monkeypatch.setattr(statement_periods, "read_original", missing)
    assert fill_statement_periods(_ctx(), store=None) == PeriodsFilled(imports=1, unreadable=1)
