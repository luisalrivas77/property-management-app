"""The stated period of the card statements stored before migration 0072 (phase 10 §7.50 3,
D650), read again from their stored originals.

`statement_import.period_end` is set by the import since 0072 (services.statements). For an
import stored earlier, `fill_statement_periods` reads its document's original through the blob
store, parses it with the card reader of its issuer (services.bank.parse_card_statement: the
first issuer's states a „Zeitraum“, Consors Finanz's reader returns none for now) and writes the
period's last day when one is stated and it is not before the import's last booking (coverage
reads no other, services.health `_covered_to`). An import that holds a period end already is not
read, so a second run writes nothing; an original that cannot be read or parsed is counted and
left, while a database error raises (the job fails and rolls back visibly). With `dry_run`
nothing is written; the counts are the same. Run by the worker job `fill_statement_periods`
(jobs.statement_periods), which holds the object store. Never the model; the counts hold no
amount, IBAN or customer number."""

from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError

from hausbuch.db.tables import statement_import as import_table
from hausbuch.schemas.bank import StatementFormat
from hausbuch.storage import BlobStore

from .bank import parse_card_statement
from .context import CommandContext
from .documents import read_original


@dataclass(slots=True)
class PeriodsFilled:
    imports: int = 0  # card statement imports without a period end, read
    filled: int = 0  # given the period end their original states (with dry_run: would be)
    no_period: int = 0  # the original states none, or one ending before the last booking
    unreadable: int = 0  # the original could not be read or parsed; left as it is


def fill_statement_periods(
    ctx: CommandContext, store: BlobStore, *, dry_run: bool = False
) -> PeriodsFilled:
    s = import_table.c
    rows = ctx.conn.execute(
        select(s.id, s.document_id, s.last_booking_on)
        .where(s.format == StatementFormat.CARD_PDF.value, s.period_end.is_(None))
        .order_by(s.created_at, s.id)
    ).all()
    result = PeriodsFilled(imports=len(rows))
    for import_id, document_id, last in rows:
        try:
            data = read_original(ctx.conn, store, document_id)
            period_end = parse_card_statement(data).statement.period_end
        except SQLAlchemyError:
            # The database failing is no unreadable original: the job fails and rolls back.
            raise
        except Exception:  # noqa: BLE001 - one unreadable original never stops the others
            result.unreadable += 1
            continue
        if period_end is None or (last is not None and period_end < last):
            result.no_period += 1
            continue
        result.filled += 1
        if not dry_run:
            ctx.conn.execute(
                update(import_table)
                .where(s.id == import_id, s.period_end.is_(None))
                .values(period_end=period_end, updated_at=ctx.now)
            )
    return result
