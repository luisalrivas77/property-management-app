"""A line's counterparty IBAN as matching reads it (phase 6 §19 (b″), D437): the line's own,
else the one carried to it from the line D433 skipped as its twin (`carried_counterparty`,
D436). One place for every reader that decides by the counterparty: the deterministic order and
its context, the learned rules, the transfer matcher. The line's API answer and its fingerprint
(rules.statements line_hash) stay over the line as its own file stated it.

A carry is written only onto a line without an IBAN of its own and at most once per line
(migration 0068's UNIQUE), so `coalesce(own, carried)` is the whole rule. The column reads
evaluate the correlated subquery only when the own IBAN is NULL (Postgres evaluates COALESCE
lazily), an index probe on (workspace_id, transaction_id); the filters keep the own column's
equality usable and add the carried lines through carried_counterparty_iban's index.
"""

from collections.abc import Iterable

from sqlalchemy import ColumnElement, Table, and_, func, or_, select

from hausbuch.db.tables import carried_counterparty as carry_table
from hausbuch.db.tables import transaction as transaction_table


def _carried(column: str, t: Table = transaction_table) -> ColumnElement:
    c = carry_table.c
    return select(c[column]).where(c.transaction_id == t.c.id).correlate(t).scalar_subquery()


def iban_hmac(t: Table = transaction_table) -> ColumnElement:
    """The line's counterparty IBAN hash: its own, else the carried one (bytes or NULL)."""
    return func.coalesce(t.c.counterparty_iban_hmac, _carried("iban_hmac", t))


def iban_masked(t: Table = transaction_table) -> ColumnElement:
    """The line's masked counterparty IBAN: its own, else the carried one."""
    return func.coalesce(t.c.counterparty_iban_masked, _carried("iban_masked", t))


def counterparty_name(t: Table = transaction_table) -> ColumnElement:
    """The line's counterparty name: its own, else the one carried with the IBAN (only carried
    when the line had none)."""
    return func.coalesce(t.c.counterparty_name, _carried("counterparty_name", t))


def has_iban(hmac: bytes, t: Table = transaction_table) -> ColumnElement[bool]:
    """The line's counterparty IBAN (own, else carried) is `hmac`."""
    return iban_in([hmac], t)


def iban_in(hmacs: Iterable[bytes], t: Table = transaction_table) -> ColumnElement[bool]:
    """The line's counterparty IBAN (own, else carried) is one of `hmacs`."""
    keys = [bytes(h) for h in hmacs]
    carried = select(carry_table.c.transaction_id).where(carry_table.c.iban_hmac.in_(keys))
    return or_(
        t.c.counterparty_iban_hmac.in_(keys),
        and_(t.c.counterparty_iban_hmac.is_(None), t.c.id.in_(carried)),
    )


def line_columns(t: Table = transaction_table) -> list[ColumnElement]:
    """Every column of the transaction table, with the counterparty's IBAN (hash and mask) and
    name read as matching reads them, under their own names: `select(*line_columns())` in place
    of `select(transaction_table)`."""
    read = {
        "counterparty_iban_hmac": iban_hmac(t),
        "counterparty_iban_masked": iban_masked(t),
        "counterparty_name": counterparty_name(t),
    }
    return [
        read[c.name].label(c.name) if c.name in read else c  # type: ignore[misc]
        for c in t.c
    ]
