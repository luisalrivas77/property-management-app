"""The Anlagen ETF tab's distributions and document counts (phase 10 §7.14, mockup 33g frames
1, 9, 11). Read only, never stored: every figure is a stored movement's amount or a count of
stored documents, summed here so the screen sums nothing.

- `distribution_years`: this year's and last year's distributions on the depots, one row per
  booked distribution (a confirmed, current movement of kind distribution), with Σ per year.
  The filter is GET /assets/performance's `_distributions` (the same accounts, kind, status
  and year), so a year's gross and tax equal that answer's `distributions_eur` and
  `distributions_tax_eur`; a payment's net is gross − tax, what its cash line books
  (services/depot.py `_cash_amount`).
- `document_counts`: the depot's documents (the private subtypes the ETF tab lists) counted
  over all of them, since the tab lists only the newest (POSTBOX_LIMIT): their number, the
  ones whose latest reading is not applied, the number per kind, and the ones stored since
  the first day of the month before `today` (frame 11's „neu seit Okt.“).
"""

from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID

from sqlalchemy import extract, func, select
from sqlalchemy.engine import Connection

from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import asset as asset_table
from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import document as document_table
from hausbuch.db.tables import proposal as proposal_table
from hausbuch.schemas.enums import AccountKind, ProposalStatus
from hausbuch.schemas.household import MovementKind, MovementStatus
from hausbuch.schemas.prices import EtfDistribution, EtfDistributionYear, EtfDocumentKind
from hausbuch.services.documents import LOCAL_TIME_ZONE

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
APPLIED = ProposalStatus.APPLIED.value


def _end(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), datetime.min.time(), UTC)


def distribution_years(conn: Connection, today: date) -> list[EtfDistributionYear]:
    """This year's and last year's distributions on the depots, newest payment first."""
    m, acc, a = movement_table.c, account_table.c, asset_table.c
    depots = [
        r.id for r in conn.execute(select(acc.id).where(acc.kind == AccountKind.DEPOT.value)).all()
    ]
    years = []
    for year in (today.year, today.year - 1):
        rows = (
            []
            if not depots
            else conn.execute(
                select(
                    m.occurred_at,
                    m.account_id,
                    acc.label,
                    m.asset_id,
                    a.name,
                    func.abs(m.eur_amount).label("gross"),
                    m.tax_withheld_eur,
                )
                .join(account_table, acc.id == m.account_id)
                .join(asset_table, a.id == m.asset_id)
                .where(
                    m.account_id.in_(depots),
                    m.kind == MovementKind.DISTRIBUTION.value,
                    m.status == MovementStatus.CONFIRMED.value,
                    m.superseded_by.is_(None),
                    m.occurred_at < _end(today),
                    extract("year", m.occurred_at) == year,
                )
                .order_by(m.occurred_at.desc(), m.id)
            ).all()
        )
        payments = []
        for r in rows:
            gross = Decimal(r.gross or 0).quantize(CENT)
            tax = Decimal(r.tax_withheld_eur or 0).quantize(CENT)
            payments.append(
                EtfDistribution(
                    on=r.occurred_at.astimezone(LOCAL_TIME_ZONE).date(),
                    account_id=r.account_id,
                    account_label=r.label,
                    asset_id=r.asset_id,
                    name=r.name,
                    gross_eur=gross,
                    tax_eur=tax,
                    net_eur=gross - tax,
                )
            )
        gross_sum = sum((p.gross_eur for p in payments), ZERO)
        tax_sum = sum((p.tax_eur for p in payments), ZERO)
        years.append(
            EtfDistributionYear(
                year=year,
                gross_eur=gross_sum,
                tax_eur=tax_sum,
                net_eur=gross_sum - tax_sum,
                payments=payments,
            )
        )
    return years


def new_since(today: date) -> date:
    """The first day of the month before `today`."""
    first = today.replace(day=1)
    return (first - timedelta(days=1)).replace(day=1)


def document_counts(
    conn: Connection, today: date
) -> tuple[int, int, list[EtfDocumentKind], date, int]:
    """(all, unread, by kind largest first, the day „new“ starts, new since then)."""
    from hausbuch.rules.extraction_parse import PRIVATE_SUBTYPES  # it imports the readers

    d, p = document_table.c, proposal_table.c
    latest = (
        select(p.status)
        .where(p.document_id == d.id)
        .order_by(p.created_at.desc())
        .limit(1)
        .scalar_subquery()
    )
    rows = conn.execute(
        select(d.subtype, d.created_at, latest.label("reading")).where(
            d.subtype.in_([s.value for s in PRIVATE_SUBTYPES])
        )
    ).all()
    since = new_since(today)
    by_kind: dict[str, int] = {}
    for r in rows:
        by_kind[r.subtype] = by_kind.get(r.subtype, 0) + 1
    kinds = [
        EtfDocumentKind(subtype=k, count=n)
        for k, n in sorted(by_kind.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
    unread = sum(1 for r in rows if r.reading != APPLIED)
    new = sum(1 for r in rows if r.created_at.astimezone(LOCAL_TIME_ZONE).date() >= since)
    return len(rows), unread, kinds, since, new


RATIO = Decimal("0.000001")
KEPT_IN_BAR = 2  # the main card's bar keeps the two largest when it has more than three


def shares(totals: dict[UUID, Decimal]) -> tuple[dict[UUID, Decimal | None], Decimal | None]:
    """Each account's total ÷ Σ the totals (None when the sum is not positive or the total is
    below zero), and the share of the accounts the main card's bar folds into „+ N weitere“:
    with more than three, all but the two largest (None otherwise)."""
    whole = sum(totals.values(), ZERO)
    if whole <= 0:
        return dict.fromkeys(totals), None

    def ratio(value: Decimal) -> Decimal | None:
        if value < 0:
            return None
        return min(Decimal(1), (value / whole).quantize(RATIO, rounding=ROUND_HALF_UP))

    each = {k: ratio(v) for k, v in totals.items()}
    if len(totals) <= KEPT_IN_BAR + 1:
        return each, None
    largest = sorted(totals.values(), reverse=True)
    return each, ratio(sum(largest[KEPT_IN_BAR:], ZERO))


__all__ = ["distribution_years", "document_counts", "new_since", "shares"]
