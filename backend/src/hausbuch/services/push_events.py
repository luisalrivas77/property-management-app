"""Web Push event detection, queueing (dedup + quiet hours), and dispatch outside DB tx.

Every event produces both privacy-safe copy (`title_private`, `body_private`, zero euro amounts)
and amounts-enabled copy (`title_amounts`, `body_amounts`). Users with `show_amounts=False`
(the default) always receive the privacy-safe copy.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, Engine, and_, exists, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import aliased

from hausbuch.auth.lookup import provisioned_workspace_ids
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import allocation as allocation_table
from hausbuch.db.tables import mortgage_rate_series as rate_table
from hausbuch.db.tables import push_delivery as delivery_table
from hausbuch.db.tables import push_subscription as subscription_table
from hausbuch.db.tables import transaction as transaction_table
from hausbuch.rules.web_push import (
    DEFAULT_TZ,
    PushCategory,
    compute_deliver_after,
    next_morning_digest_at,
)
from hausbuch.schemas.allocation import AllocationCategory, AllocationStatus
from hausbuch.schemas.health import InvestBudgetStatus
from hausbuch.schemas.household import BudgetClass
from hausbuch.schemas.performance import FlatRateVerdict
from hausbuch.schemas.push import PushDeliveryStatus
from hausbuch.schemas.reminders import Reminder, ReminderKind
from hausbuch.services import (
    deductions,
    fixed_budget,
    goal,
    health,
    holdings,
    performance,
    properties,
    reminders,
    review,
)
from hausbuch.services.prices.http import Fetch, urllib_fetch
from hausbuch.services.push import get_preferences, send_web_push, vapid_configured
from hausbuch.settings import Settings

logger = logging.getLogger("hausbuch.services.push_events")

MAX_DELIVERY_ATTEMPTS = 3
MORTGAGE_MOVE_THRESHOLD = Decimal("0.0010")  # 10 basis points (0.10 percentage points)
SALARY_AND_RENT_LOOKBACK_DAYS = 2
SALARY_CATEGORIES = (
    AllocationCategory.HH_SALARY.value,
    AllocationCategory.HH_WAGE_REPLACEMENT.value,
)
RENT_CATEGORIES = (
    AllocationCategory.RENT_COLD.value,
    AllocationCategory.OPERATING_COSTS_PREPAYMENT.value,
)
BANK_REMINDER_KINDS = frozenset({ReminderKind.SYNC_STALE, ReminderKind.STATEMENT_DUE})
DEDICATED_REMINDER_KINDS = BANK_REMINDER_KINDS | frozenset(
    {ReminderKind.RENT_MISSING, ReminderKind.SELL_READY}
)


@dataclass(frozen=True)
class PushCandidate:
    """One deduplicated push notification candidate with both privacy-safe and full copy."""

    category: PushCategory
    dedup_key: str
    title_private: str
    body_private: str
    title_amounts: str
    body_amounts: str
    url: str
    is_morning_digest: bool = False


@dataclass
class PushDispatchResult:
    """Aggregate counts from one `deliver_due_pushes` run (no personal data)."""

    due: int = 0
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    revoked: int = 0


def _fmt_eur(value: Decimal) -> str:
    sign = "-" if value < 0 else ""
    abs_val = abs(value).quantize(Decimal("0.01"))
    whole, frac = f"{abs_val:.2f}".split(".")
    grouped = f"{int(whole):,}".replace(",", ".")
    return f"{sign}{grouped},{frac} €"


def _fmt_pct(value: Decimal) -> str:
    pct = (value * Decimal("100")).quantize(Decimal("0.01"))
    return f"{str(pct).replace('.', ',')} %"


def _current_month(today: date) -> str:
    return f"{today.year:04d}-{today.month:02d}"


def _detect_bank_sync_and_statements(open_reminders: list[Reminder]) -> list[PushCandidate]:
    hits = [r for r in open_reminders if r.kind in BANK_REMINDER_KINDS]
    candidates: list[PushCandidate] = []
    for reminder in hits:
        body = (
            "Eine Bankverbindung sollte aktualisiert werden."
            if reminder.kind is ReminderKind.SYNC_STALE
            else "Ein neuer Kontoauszug steht aus."
        )
        candidates.append(
            PushCandidate(
                category=PushCategory.BANK_SYNC_AND_STATEMENTS,
                dedup_key=f"bank:{reminder.id}"[:256],
                title_private="Konten & Auszüge",
                body_private=body,
                title_amounts="Konten & Auszüge",
                body_amounts=body,
                url="/accounts",
            )
        )
    return candidates


def _detect_salary_and_rent(
    conn: Connection, open_reminders: list[Reminder], today: date
) -> list[PushCandidate]:
    candidates: list[PushCandidate] = []
    cutoff = today - timedelta(days=SALARY_AND_RENT_LOOKBACK_DAYS)
    a = allocation_table
    newer = aliased(allocation_table)
    tx = transaction_table
    superseded = exists(select(1).where(newer.c.supersedes_id == a.c.id))
    rows = conn.execute(
        select(
            tx.c.id,
            tx.c.booking_date,
            a.c.category,
            a.c.amount,
        )
        .join(a, a.c.transaction_id == tx.c.id)
        .where(
            and_(
                tx.c.excluded_as_duplicate_of.is_(None),
                tx.c.is_pending.is_(False),
                tx.c.booking_date >= cutoff,
                tx.c.booking_date <= today,
                a.c.status == AllocationStatus.CONFIRMED.value,
                a.c.amount > 0,
                a.c.category.in_(SALARY_CATEGORIES + RENT_CATEGORIES),
                ~superseded,
            )
        )
        .order_by(tx.c.booking_date, tx.c.id)
    ).all()

    salary_by_tx: dict[UUID, Decimal] = {}
    salary_cats_by_tx: dict[UUID, set[str]] = {}
    rent_by_tx: dict[UUID, Decimal] = {}
    for r in rows:
        if r.category in SALARY_CATEGORIES:
            salary_by_tx[r.id] = salary_by_tx.get(r.id, Decimal("0.00")) + Decimal(r.amount)
            salary_cats_by_tx.setdefault(r.id, set()).add(r.category)
        elif r.category in RENT_CATEGORIES:
            rent_by_tx[r.id] = rent_by_tx.get(r.id, Decimal("0.00")) + Decimal(r.amount)

    for tx_id, amount in salary_by_tx.items():
        only_replacement = salary_cats_by_tx.get(tx_id) == {
            AllocationCategory.HH_WAGE_REPLACEMENT.value
        }
        candidates.append(
            PushCandidate(
                category=PushCategory.SALARY_AND_RENT,
                dedup_key=f"salary:{tx_id}",
                title_private="Lohnersatz eingegangen"
                if only_replacement
                else "Gehalt eingegangen",
                body_private="Eine neue Lohnersatzleistung wurde verbucht."
                if only_replacement
                else "Ein neuer Gehaltseingang wurde verbucht.",
                title_amounts="Lohnersatz eingegangen"
                if only_replacement
                else "Gehalt eingegangen",
                body_amounts=f"Lohnersatz über {_fmt_eur(amount)} verbucht."
                if only_replacement
                else f"Gehalt über {_fmt_eur(amount)} verbucht.",
                url="/household",
            )
        )

    for tx_id, amount in rent_by_tx.items():
        candidates.append(
            PushCandidate(
                category=PushCategory.SALARY_AND_RENT,
                dedup_key=f"rent_in:{tx_id}",
                title_private="Miete eingegangen",
                body_private="Eine Mietzahlung wurde verbucht.",
                title_amounts="Miete eingegangen",
                body_amounts=f"Mietzahlung über {_fmt_eur(amount)} verbucht.",
                url="/properties",
            )
        )

    for reminder in open_reminders:
        if reminder.kind is not ReminderKind.RENT_MISSING:
            continue
        body = "Eine erwartete Miete ist noch offen."
        candidates.append(
            PushCandidate(
                category=PushCategory.SALARY_AND_RENT,
                dedup_key=f"rent_missing:{reminder.id}"[:256],
                title_private="Miete offen",
                body_private=body,
                title_amounts="Miete offen",
                body_amounts=body,
                url="/properties",
            )
        )
    return candidates


def _detect_inbox_items(conn: Connection, today: date, now: datetime) -> list[PushCandidate]:
    items = review.inbox(conn, today=today, now=now)
    if not items:
        return []
    count = len(items)
    body = (
        "1 Eintrag wartet in Zu prüfen." if count == 1 else f"{count} Einträge warten in Zu prüfen."
    )
    return [
        PushCandidate(
            category=PushCategory.INBOX_ITEMS,
            dedup_key=f"inbox:{today.isoformat()}",
            title_private="Zu prüfen",
            body_private=body,
            title_amounts="Zu prüfen",
            body_amounts=body,
            url="/inbox",
        )
    ]


def _detect_invest_budget_ready(conn: Connection, today: date) -> list[PushCandidate]:
    month = _current_month(today)
    views = health.health_months(conn, month, month, today)
    if not views:
        return []
    budget = views[0].invest_budget
    if budget is None:
        return []
    if (
        budget.status not in (InvestBudgetStatus.READY, InvestBudgetStatus.CARD_SETTLED)
        or budget.remaining <= 0
    ):
        return []
    return [
        PushCandidate(
            category=PushCategory.INVEST_BUDGET_READY,
            dedup_key=f"invest_budget:{month}",
            title_private="Anlage-Budget bereit",
            body_private="Für diesen Monat ist Geld zum Anlegen frei.",
            title_amounts="Anlage-Budget bereit",
            body_amounts=f"Noch {_fmt_eur(budget.remaining)} frei zum Anlegen.",
            url="/household",
        )
    ]


def _detect_budget_crossed(conn: Connection, today: date) -> list[PushCandidate]:
    view = fixed_budget.fixed_budget(conn, today)
    if not view.judgement:
        return []
    wants_rows = [row for row in view.judgement if row.budget_class is BudgetClass.WANT]
    if not wants_rows:
        return []
    wants_budget = sum((Decimal(row.budget) for row in wants_rows), Decimal("0.00"))
    wants_spent = sum((Decimal(row.spent) for row in wants_rows), Decimal("0.00"))
    if wants_spent <= wants_budget:
        return []
    over = wants_spent - wants_budget
    return [
        PushCandidate(
            category=PushCategory.BUDGET_CROSSED,
            dedup_key=f"budget_crossed:{view.month}:wants",
            title_private="Wünsche-Budget überschritten",
            body_private="Das monatliche Wünsche-Budget ist überschritten.",
            title_amounts="Wünsche-Budget überschritten",
            body_amounts=f"Wünsche-Budget um {_fmt_eur(over)} überschritten.",
            url="/household",
        )
    ]


def _detect_goal_plan_moved(conn: Connection, today: date) -> list[PushCandidate]:
    answer = goal.goal(conn, today)
    path = answer.goal_path
    if path is None or path.adopted is None or not path.adopted.moved:
        return []
    month = _current_month(today)
    return [
        PushCandidate(
            category=PushCategory.GOAL_PLAN_MOVED,
            dedup_key=f"goal_plan_moved:{month}",
            title_private="Zielplan prüfen",
            body_private="Die Grundlagen eures Zielplans haben sich verschoben.",
            title_amounts="Zielplan prüfen",
            body_amounts="Die Grundlagen eures Zielplans haben sich verschoben.",
            url="/household?tab=ziel",
        )
    ]


def _detect_crypto_alerts(
    conn: Connection, open_reminders: list[Reminder], today: date
) -> list[PushCandidate]:
    candidates: list[PushCandidate] = []
    for reminder in open_reminders:
        if reminder.kind is not ReminderKind.SELL_READY:
            continue
        body = "1 Krypto-Position ist steuerfrei verkaufbar."
        candidates.append(
            PushCandidate(
                category=PushCategory.CRYPTO_ALERTS,
                dedup_key=f"crypto_sell:{reminder.id}"[:256],
                title_private="Krypto-Hinweis",
                body_private=body,
                title_amounts="Krypto-Hinweis",
                body_amounts=body,
                url="/assets?tab=krypto",
            )
        )

    summary = holdings.crypto_holdings(conn, today, today=today)
    month = _current_month(today)
    seen_coins: set[str] = set()
    for coin in summary.coins:
        if coin.average is None or not coin.average.below or coin.units <= 0:
            continue
        coin_key = str(coin.coin_id or coin.asset_id)
        if coin_key in seen_coins:
            continue
        seen_coins.add(coin_key)
        symbol = coin.symbol or coin.name or coin_key
        candidates.append(
            PushCandidate(
                category=PushCategory.CRYPTO_ALERTS,
                dedup_key=f"crypto_dip:{coin_key}:{month}"[:256],
                title_private="Krypto unter Ø Kaufpreis",
                body_private="1 gehaltener Coin liegt mehr als 10 % unter dem Ø Kaufpreis.",
                title_amounts="Krypto unter Ø Kaufpreis",
                body_amounts=f"{symbol} über 10 % unter Ø Kaufpreis.",
                url="/assets?tab=krypto",
            )
        )
    return candidates


def _detect_deductible_found(conn: Connection, today: date) -> list[PushCandidate]:
    overview = deductions.deduction_overview(conn, today.year, today=today)
    candidates: list[PushCandidate] = []
    for group in overview.groups:
        for card in group.cards:
            body = f"1 neuer Steuer-Hinweis für {today.year} gefunden."
            candidates.append(
                PushCandidate(
                    category=PushCategory.DEDUCTIBLE_FOUND,
                    dedup_key=f"deductible:{today.year}:{card.key}"[:256],
                    title_private="Absetzbares gefunden",
                    body_private=body,
                    title_amounts="Absetzbares gefunden",
                    body_amounts=body,
                    url="/tax",
                )
            )
    return candidates


def _detect_deadlines(open_reminders: list[Reminder], today: date) -> list[PushCandidate]:
    digest_items = [r for r in open_reminders if r.kind not in DEDICATED_REMINDER_KINDS]
    if not digest_items:
        return []
    count = len(digest_items)
    body = (
        "1 Frist oder Erinnerung steht heute an."
        if count == 1
        else f"{count} Fristen oder Erinnerungen stehen an."
    )
    return [
        PushCandidate(
            category=PushCategory.DEADLINES,
            dedup_key=f"deadlines:{today.isoformat()}",
            title_private="Fristen & Erinnerungen",
            body_private=body,
            title_amounts="Fristen & Erinnerungen",
            body_amounts=body,
            url="/",
            is_morning_digest=True,
        )
    ]


def _detect_flat_rate_shortfall(conn: Connection, today: date) -> list[PushCandidate]:
    candidates: list[PushCandidate] = []
    for prop in properties.list_properties(conn):
        check = performance.property_flat_rate_check(conn, prop.id, today=today)
        latest_plan_key = str(check.plans[-1].document_id) if check.plans else None
        for tenancy in check.tenancies:
            if tenancy.verdict is not FlatRateVerdict.RAISE:
                continue
            rate_key = latest_plan_key or str(tenancy.pauschale)
            rise = Decimal(tenancy.rise or Decimal("0.00"))
            private_body = "Eine Nebenkosten-Pauschale liegt unter den aktuellen Kosten."
            amounts_body = (
                f"Pauschale ca. {_fmt_eur(rise)}/Monat zu niedrig." if rise > 0 else private_body
            )
            candidates.append(
                PushCandidate(
                    category=PushCategory.FLAT_RATE_SHORTFALL,
                    dedup_key=f"flat_rate:{tenancy.tenancy_id}:{rate_key}"[:256],
                    title_private="Pauschale prüfen",
                    body_private=private_body,
                    title_amounts="Pauschale prüfen",
                    body_amounts=amounts_body,
                    url="/properties",
                )
            )
    return candidates


def _detect_mortgage_rate_move(conn: Connection) -> list[PushCandidate]:
    rows = conn.execute(
        select(rate_table.c.period, rate_table.c.rate)
        .where(rate_table.c.series_key == "5_10y")
        .order_by(rate_table.c.period.desc())
        .limit(2)
    ).all()
    if len(rows) < 2:
        return []
    latest, prior = rows[0], rows[1]
    diff = Decimal(latest.rate) - Decimal(prior.rate)
    if abs(diff) < MORTGAGE_MOVE_THRESHOLD:
        return []
    direction = "gestiegen" if diff > 0 else "gefallen"
    return [
        PushCandidate(
            category=PushCategory.MORTGAGE_RATE_MOVE,
            dedup_key=f"mortgage_rate:{latest.period}",
            title_private="Bauzinsen bewegt",
            body_private=f"Der 5–10-Jahres-Bauzins ist für {latest.period} deutlich {direction}.",
            title_amounts="Bauzinsen bewegt",
            body_amounts=(
                f"5–10 J.: {_fmt_pct(Decimal(latest.rate))} ({direction}, "
                f"zuvor {_fmt_pct(Decimal(prior.rate))})."
            ),
            url="/household?tab=hauskauf",
        )
    ]


def collect_workspace_push_candidates(
    conn: Connection, today: date, now: datetime
) -> list[PushCandidate]:
    """Run all 11 workspace push detectors safely; one detector failure never blocks the others."""
    candidates: list[PushCandidate] = []
    open_reminders: list[Reminder] = []
    try:
        open_reminders = [
            r for r in reminders.list_reminders(conn, today) if r.visible_from <= today
        ]
    except Exception as exc:  # noqa: BLE001 - isolate reminder read failure
        logger.warning("push detector reminders failed (%s)", type(exc).__name__)

    detectors = (
        ("bank_sync_and_statements", lambda: _detect_bank_sync_and_statements(open_reminders)),
        ("salary_and_rent", lambda: _detect_salary_and_rent(conn, open_reminders, today)),
        ("inbox_items", lambda: _detect_inbox_items(conn, today, now)),
        ("invest_budget_ready", lambda: _detect_invest_budget_ready(conn, today)),
        ("budget_crossed", lambda: _detect_budget_crossed(conn, today)),
        ("goal_plan_moved", lambda: _detect_goal_plan_moved(conn, today)),
        ("crypto_alerts", lambda: _detect_crypto_alerts(conn, open_reminders, today)),
        ("deductible_found", lambda: _detect_deductible_found(conn, today)),
        ("deadlines", lambda: _detect_deadlines(open_reminders, today)),
        ("flat_rate_shortfall", lambda: _detect_flat_rate_shortfall(conn, today)),
        ("mortgage_rate_move", lambda: _detect_mortgage_rate_move(conn)),
    )
    for name, detector in detectors:
        try:
            with conn.begin_nested():
                candidates.extend(detector())
        except Exception as exc:  # noqa: BLE001 - isolate each detector with savepoint
            logger.warning("push detector %s failed (%s)", name, type(exc).__name__)
    return candidates


def queue_candidates_for_workspace(
    conn: Connection,
    workspace_id: UUID,
    today: date,
    now: datetime,
    *,
    candidates: list[PushCandidate] | None = None,
) -> int:
    """Queue deduplicated `push_delivery` rows for subscribed users in a workspace."""
    subscribed_users = [
        row[0]
        for row in conn.execute(
            select(subscription_table.c.user_id)
            .where(subscription_table.c.revoked_at.is_(None))
            .distinct()
        ).all()
    ]
    if not subscribed_users:
        return 0

    found = (
        collect_workspace_push_candidates(conn, today, now) if candidates is None else candidates
    )
    if not found:
        return 0

    queued = 0
    for user_id in subscribed_users:
        prefs = get_preferences(conn, user_id)
        for cand in found:
            if not prefs.enabled_categories.get(cand.category, True):
                continue
            deliver_after = (
                next_morning_digest_at(now, hour=8, tz=DEFAULT_TZ)
                if cand.is_morning_digest
                else compute_deliver_after(
                    now,
                    quiet_hours_enabled=prefs.quiet_hours_enabled,
                    quiet_start_hour=prefs.quiet_start_hour,
                    quiet_end_hour=prefs.quiet_end_hour,
                    tz=DEFAULT_TZ,
                )
            )
            stmt = (
                pg_insert(delivery_table)
                .values(
                    workspace_id=workspace_id,
                    user_id=user_id,
                    category=cand.category.value,
                    dedup_key=cand.dedup_key,
                    title_private=cand.title_private,
                    body_private=cand.body_private,
                    title_amounts=cand.title_amounts,
                    body_amounts=cand.body_amounts,
                    url=cand.url,
                    status=PushDeliveryStatus.PENDING.value,
                    deliver_after=deliver_after,
                    attempts=0,
                    created_at=now,
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        delivery_table.c.workspace_id,
                        delivery_table.c.user_id,
                        delivery_table.c.dedup_key,
                    ]
                )
                .returning(delivery_table.c.id)
            )
            if conn.execute(stmt).scalar_one_or_none() is not None:
                queued += 1
    return queued


@dataclass(frozen=True)
class _QueuedDelivery:
    workspace_id: UUID
    delivery_id: UUID
    user_id: UUID
    category: str
    url: str
    title: str
    body: str
    attempts: int
    subscriptions: list[tuple[UUID, str, str, str]]


def _coalesced_body(category: str, count: int) -> str:
    if category == PushCategory.DEDUCTIBLE_FOUND.value:
        return f"{count} neue Steuer-Hinweise gefunden."
    if category == PushCategory.CRYPTO_ALERTS.value:
        return f"{count} Krypto-Hinweise warten in Anlagen › Krypto."
    if category == PushCategory.BANK_SYNC_AND_STATEMENTS.value:
        return f"{count} Konten oder Auszüge erfordern Aufmerksamkeit."
    if category == PushCategory.SALARY_AND_RENT.value:
        return f"{count} neue Gehalts- oder Miet-Ereignisse."
    return f"{count} neue Hinweise warten in Hausbuch."


def deliver_due_pushes(
    engine: Engine,
    settings: Settings,
    *,
    now: datetime | None = None,
    workspace_ids: list[UUID] | None = None,
    fetch: Fetch = urllib_fetch,
) -> PushDispatchResult:
    """Deliver all due pending pushes with HTTP strictly outside any DB transaction."""
    result = PushDispatchResult()
    if not vapid_configured(settings):
        return result

    ts = (now or datetime.now(UTC)).astimezone(UTC)
    ws_ids = provisioned_workspace_ids(engine) if workspace_ids is None else list(workspace_ids)

    queued: list[_QueuedDelivery] = []
    skipped_rows: list[tuple[UUID, UUID]] = []

    for ws_id in sorted(set(ws_ids)):
        with workspace_transaction(engine, ws_id) as conn:
            due_rows = conn.execute(
                select(
                    delivery_table.c.id,
                    delivery_table.c.user_id,
                    delivery_table.c.category,
                    delivery_table.c.title_private,
                    delivery_table.c.body_private,
                    delivery_table.c.title_amounts,
                    delivery_table.c.body_amounts,
                    delivery_table.c.url,
                    delivery_table.c.attempts,
                )
                .where(
                    and_(
                        delivery_table.c.status == PushDeliveryStatus.PENDING.value,
                        delivery_table.c.deliver_after <= ts,
                        delivery_table.c.attempts < MAX_DELIVERY_ATTEMPTS,
                    )
                )
                .order_by(delivery_table.c.deliver_after, delivery_table.c.created_at)
            ).all()
            if not due_rows:
                continue

            sub_rows = conn.execute(
                select(
                    subscription_table.c.id,
                    subscription_table.c.user_id,
                    subscription_table.c.endpoint,
                    subscription_table.c.p256dh,
                    subscription_table.c.auth,
                ).where(subscription_table.c.revoked_at.is_(None))
            ).all()
            subs_by_user: dict[UUID, list[tuple[UUID, str, str, str]]] = {}
            for sub in sub_rows:
                subs_by_user.setdefault(sub.user_id, []).append(
                    (sub.id, sub.endpoint, sub.p256dh, sub.auth)
                )

            prefs_by_user = {
                uid: get_preferences(conn, uid) for uid in {row.user_id for row in due_rows}
            }
            for row in due_rows:
                user_subs = subs_by_user.get(row.user_id, [])
                if not user_subs:
                    skipped_rows.append((ws_id, row.id))
                    continue
                prefs = prefs_by_user[row.user_id]
                title = row.title_amounts if prefs.show_amounts else row.title_private
                body = row.body_amounts if prefs.show_amounts else row.body_private
                queued.append(
                    _QueuedDelivery(
                        workspace_id=ws_id,
                        delivery_id=row.id,
                        user_id=row.user_id,
                        category=row.category,
                        url=row.url,
                        title=title,
                        body=body,
                        attempts=int(row.attempts),
                        subscriptions=user_subs,
                    )
                )

    result.due = len(queued) + len(skipped_rows)

    for ws_id, delivery_id in skipped_rows:
        with workspace_transaction(engine, ws_id) as conn:
            conn.execute(
                update(delivery_table)
                .where(delivery_table.c.id == delivery_id)
                .values(status=PushDeliveryStatus.SKIPPED.value)
            )
        result.skipped += 1

    # Coalesce multiple due rows of the same (workspace, user, category) into one push so a
    # burst (e.g. multiple new deductible items or dipping coins) triggers a single notification
    # while still marking every individual dedup row sent.
    batches: dict[tuple[UUID, UUID, str], list[_QueuedDelivery]] = {}
    for item in queued:
        batches.setdefault((item.workspace_id, item.user_id, item.category), []).append(item)

    # Perform all HTTPS Web Push requests outside any database transaction.
    for group in batches.values():
        lead = group[0]
        body = lead.body if len(group) == 1 else _coalesced_body(lead.category, len(group))
        payload = {
            "title": lead.title,
            "body": body,
            "url": lead.url,
            "tag": f"hausbuch-{lead.category}",
        }
        any_sent = False
        last_error: str | None = None
        succeeded_sub_ids: list[UUID] = []
        revoked_sub_ids: list[UUID] = []
        for sub_id, endpoint, p256dh, auth in lead.subscriptions:
            ok, _status, error = send_web_push(
                endpoint, p256dh, auth, payload, settings, fetch=fetch
            )
            if ok:
                any_sent = True
                succeeded_sub_ids.append(sub_id)
            elif error == "gone":
                revoked_sub_ids.append(sub_id)
                last_error = error
            else:
                last_error = error

        with workspace_transaction(engine, lead.workspace_id) as conn:
            if succeeded_sub_ids:
                conn.execute(
                    update(subscription_table)
                    .where(subscription_table.c.id.in_(succeeded_sub_ids))
                    .values(last_used_at=ts)
                )
            if revoked_sub_ids:
                conn.execute(
                    update(subscription_table)
                    .where(subscription_table.c.id.in_(revoked_sub_ids))
                    .values(revoked_at=ts)
                )
            for item in group:
                next_attempts = item.attempts + 1
                if any_sent:
                    conn.execute(
                        update(delivery_table)
                        .where(delivery_table.c.id == item.delivery_id)
                        .values(
                            status=PushDeliveryStatus.SENT.value,
                            attempts=next_attempts,
                            last_error=None,
                            sent_at=ts,
                        )
                    )
                else:
                    final_status = (
                        PushDeliveryStatus.FAILED.value
                        if next_attempts >= MAX_DELIVERY_ATTEMPTS
                        else PushDeliveryStatus.PENDING.value
                    )
                    conn.execute(
                        update(delivery_table)
                        .where(delivery_table.c.id == item.delivery_id)
                        .values(
                            status=final_status,
                            attempts=next_attempts,
                            last_error=last_error,
                        )
                    )

        if any_sent:
            result.sent += len(group)
        else:
            result.failed += len(group)
        result.revoked += len(revoked_sub_ids)

    return result
