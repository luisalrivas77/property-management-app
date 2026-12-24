"""The Anlagen screen's reads and the two price commands (docs/phases/phase-6.md D167, D174,
§12, §13; phase 6 step 5b).

- `assets_overview(conn, on)`: the Übersicht tab (mockup 09): per depot, exchange and wallet
  account its positions on `on` (units = Σ confirmed, current movements through that day),
  each with the price `rules.valuation.price_on` picks (date first, then source), its source
  and day, the value, the stale marker after seven days, and „Kurs aus dem letzten Bericht“
  for a fund whose issuer has no adapter and is priced by a depot report (D174 (4)). EUR is a
  cash asset at 1.0; USD, GBP and CHF are valued by their ECB rows. On an exchange account
  a trade's EUR leg is never its own movement but the eur_amount of the coin's acquisition or
  disposal (D178 (3)), so the account's EUR also takes those (`rules.exchange.positions`, as
  the exchange page reconciles; 15 Nov 2026, Luis: „It says that Binance has 4k in euros
  which is not the case“: the sum of movements alone showed every EUR deposit and none of
  the EUR spent). A depot's cash is its bank lines, not movements, so a depot takes none.
- `list_assets`, `update_asset` (PATCH: the name, and a coin's CoinGecko id and Kraken pair:
  „Kursquelle wählen“), `record_price` (POST: a typed `user` price, „Kurs eintragen“).
- `price_inbox_items(conn, now)`: the Zu prüfen cards, computed on read like the depot's:
  `price_source_failed` (D174 (4): a held ETF whose issuer's file failed on seven daily runs
  in a row, until a run succeeds or a person types a price; since 16 Nov 2026 also a fund
  whose source is a catalogue reference no row stored yet, named by the runs' events, and,
  at once, a fund whose NAV is in a currency the ECB publishes no rate for, naming the
  currency) and `price_no_source` (D167 (1):
  a held coin with neither a CoinGecko id nor a Kraken pair, „Kursquelle wählen“; a held fund
  or stock with no adapter and no price at all, which the next depot report or a typed price
  values), and `price_report_differs` (D264 (7): on the newest day a depot report priced a
  fund, its issuer NAV, else its Lang & Schwarz price, more than 2 % from the report's price;
  it only alerts, and ends with a newer report or a price typed for that day). A fund priced
  by Lang & Schwarz (D264) says so: `AssetRow.price_venue`, and its failure card names the
  exchange, which the runs' notes carry as the issuer `ls_tc`.

The reconciled date (D167 (4), D165 (3)): units come from the confirmed movements, which
the trade confirmations and the exchange imports write. On a depot account the latest
current depot report on or before `on` is checked on read against today's movements
(`rules.depot.reconcile_holdings`, the holdings card's check, a fund held but not listed
counting as 0 by omission; never the stored `reconciled` flag). A fund that disagrees is
bounded by the newest earlier report at which it agreed, or by NEVER_RECONCILED, so
`valuation.value` leaves it unvalued (valuation.not_valued), out of the total and counted
in `unvalued_positions`; a trade confirmation applied later that makes it agree values it
again without a new report. A fund that agrees, and every position of an account with no
report, keeps `reconciled_through` None and is valued on any later day (units x price): a
report is not a ceiling the day after it. Step 6's net worth may bound the exchange
accounts once their imports (5a) state their reconciliation.
"""

from collections import defaultdict
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, and_, func, insert, or_, select, update

from hausbuch import i18n
from hausbuch.db.tables import account as account_table
from hausbuch.db.tables import asset as asset_table
from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import holding_statement as holding_table
from hausbuch.db.tables import price as price_table
from hausbuch.rules import depot as depot_rules
from hausbuch.rules import errors as E
from hausbuch.rules import exchange as exchange_rules
from hausbuch.rules import valuation
from hausbuch.rules.errors import RuleError
from hausbuch.rules.fund_sources import FundFacts, offers
from hausbuch.schemas.api import InboxItem, InboxItemKind
from hausbuch.schemas.enums import AccountKind, EntityType
from hausbuch.schemas.events import EventType, PriceRecorded, PriceSourceChosen, Updated
from hausbuch.schemas.household import (
    AssetKind,
    AssetPatch,
    HoldingSource,
    MovementStatus,
    Position,
)
from hausbuch.schemas.prices import (
    AssetPriceRow,
    AssetRow,
    AssetsOverview,
    EtfAccountToday,
    EtfPositionToday,
    EtfToday,
    FundSourceOffer,
    OverviewAccount,
    OverviewPosition,
    PriceLabel,
    PricePoint,
    PriceSourceKind,
    TypedPriceBody,
)
from hausbuch.services.context import CommandContext
from hausbuch.services.depot import MovementReads, etf_overview, latest_report_agreement
from hausbuch.services.events import append_event, diff_changes
from hausbuch.services.lookup import require_row
from hausbuch.services.timed_items import TimedItems, leaves_window
from hausbuch.services.wallet_groups import waiting

from .. import plan_inputs
from . import lang_schwarz
from . import texts as price_texts
from .assets import (
    FundSource,
    NavSource,
    chosen_sources,
    fund_source,
    nav_source,
    price_ids,
    stored_nav_sources,
)
from .fetch import (
    STREAK_WINDOW_DAYS,
    exchange_ids,
    failure_runs_from,
    fetched_runs,
    fund_notes_from,
    held_subquery,
)
from .issuer_nav import ADAPTERS, ISSUER_NAMES, issuer_name
from .texts import TEXTS as T

S = PriceSourceKind
ASSET_ACCOUNT_KINDS = (AccountKind.DEPOT, AccountKind.EXCHANGE, AccountKind.WALLET)
# A person's or a document's price: it values the fund while its issuer's file fails.
_HAND_SOURCES = (S.USER, S.TRADE, S.STATEMENT)


# --- reads ----------------------------------------------------------------------------------


def _latest_prices(
    conn: Connection, asset_ids: set[UUID], on: date, today: date | None = None
) -> dict[UUID, PricePoint]:
    """Per asset the row price_on picks on `on`: only the rows of each asset's latest day on
    or before `on` are read (date first, D167 (2)). A chain asset with a `priced_as` asset
    (phase 7 D180 (3)) is valued from its own rows and that asset's together; the row chosen
    keeps the asset_id it was stored under. `today` (phase 10 D291): a live read passes the
    Berlin day; a `spot` row is read only when `on` is that day, and is left out of the
    latest-day search otherwise, so a day with only spot rows never hides the close before
    it."""
    if not asset_ids:
        return {}
    a = asset_table.c
    twin_of: dict[UUID, UUID] = dict(
        conn.execute(
            select(a.id, a.priced_as_asset_id).where(
                a.id.in_(asset_ids), a.priced_as_asset_id.is_not(None)
            )
        ).all()
    )
    read = set(asset_ids) | set(twin_of.values())
    p = price_table.c
    readable = (
        or_(p.source != S.SPOT.value, p.on == on)
        if valuation.reads_spot(on, today)
        else p.source != S.SPOT.value
    )
    day = (
        select(p.asset_id, func.max(p.on).label("on"))
        .where(p.asset_id.in_(read), p.on <= on, readable)
        .group_by(p.asset_id)
        .subquery()
    )
    rows = conn.execute(
        select(p.asset_id, p.on, p.price_eur, p.source, p.fetched_at)
        .join(day, and_(p.asset_id == day.c.asset_id, p.on == day.c.on))
        .where(readable)
    ).all()
    points: dict[UUID, list[PricePoint]] = defaultdict(list)
    for r in rows:
        points[r.asset_id].append(
            PricePoint(
                asset_id=r.asset_id,
                on=r.on,
                price_eur=r.price_eur,
                source=S(r.source),
                fetched_at=r.fetched_at,
            )
        )
    chosen = {
        asset_id: valuation.price_on(
            points.get(asset_id, []),
            on,
            priced_as=points.get(twin_of[asset_id], []) if asset_id in twin_of else (),
            today=today,
        )
        for asset_id in asset_ids
    }
    return {k: v for k, v in chosen.items() if v is not None}


def _fund(kind: AssetKind, isin: str | None, stored: NavSource | None) -> FundSource | None:
    """A fund's issuer source as the fetch sees it: the registry, else the stored reference
    from the issuer's catalogue (D174 amended 16 Nov 2026)."""
    if kind is not AssetKind.ETF:
        return None
    return nav_source(fund_source(isin), isin, stored)


def newest_spot(conn: Connection, on: date) -> datetime | None:
    """Phase 10 D291: the moment of the newest price read on demand („Jetzt aktualisieren“)
    stored for the day `on`, or None."""
    p = price_table.c
    return conn.execute(
        select(func.max(p.fetched_at)).where(p.source == S.SPOT.value, p.on == on)
    ).scalar_one()


def _label(point: PricePoint, fund: FundSource | None) -> PriceLabel:
    issuer = None
    if point.source is S.ISSUER_NAV and fund is not None:
        issuer = issuer_name(fund.issuer)
    return PriceLabel(
        source=point.source,
        on=point.on,
        price_eur=point.price_eur,
        issuer=issuer,
        # D291: „Stand <Uhrzeit>“ beside a value priced by a price read on demand.
        read_at=point.fetched_at if point.source is S.SPOT else None,
    )


def _is_euro(row: Any) -> bool:
    return row.kind == AssetKind.CASH.value and (row.symbol or row.currency) == "EUR"


# A fund whose latest report disagrees and no earlier report agreed: never valued.
NEVER_RECONCILED = date.min


def _depot_reports(
    conn: Connection, account_ids: Sequence[UUID], on: date
) -> dict[UUID, list[Any]]:
    """The current report positions on or before `on` of these depot accounts, per account,
    in one statement (phase 10 §7.30 (b), D405: it was one per depot)."""
    if not account_ids:
        return {}
    h = holding_table.c
    out: dict[UUID, list[Any]] = defaultdict(list)
    for r in conn.execute(
        select(h.account_id, h.asset_id, h.as_of, h.declared_units).where(
            h.account_id.in_(account_ids),
            h.source == HoldingSource.REPORT.value,
            h.superseded_by.is_(None),
            h.as_of <= on,
        )
    ):
        out[r.account_id].append(r)
    return out


def _depot_bounds(
    account_id: UUID, rows: Sequence[Any], depot_movements: MovementReads
) -> dict[UUID, date]:
    """The depot's funds that its latest current report on or before `on` contradicts, each
    with the newest earlier report date at which it agreed (else NEVER_RECONCILED). Re-run
    on read against today's movements, as the holdings card does (services.depot). `rows`:
    its current report positions on or before `on` (`_depot_reports`)."""
    if not rows:
        return {}
    declared: dict[date, dict[UUID, Decimal]] = defaultdict(dict)
    for r in rows:
        declared[r.as_of][r.asset_id] = r.declared_units
    days = sorted(declared, reverse=True)
    movements = depot_movements(account_id)
    agreed: dict[date, dict[UUID, bool]] = {}

    def agrees(day: date) -> dict[UUID, bool]:
        if day not in agreed:
            checks = depot_rules.reconcile_holdings(day, declared[day], movements)
            agreed[day] = {c.asset: c.reconciled for c in checks}
        return agreed[day]

    return {
        asset: next((day for day in days[1:] if agrees(day).get(asset)), NEVER_RECONCILED)
        for asset, reconciled in agrees(days[0]).items()
        if not reconciled
    }


def assets_overview(conn: Connection, on: date, today: date | None = None) -> AssetsOverview:
    """The Anlagen Übersicht tab: the positions of `assets_overview_with`, plus each depot's
    cash balance and the money on its way to it, the net worth's own account lines (D292),
    so a depot's total and the tab's total equal their lines in the net worth. Only the
    screen adds them: the net worth reads `assets_overview_with` for the positions alone
    and its account lines separately, so they are never counted twice. `today` (D291): the
    live read's Berlin day, so a coin's price read on demand values today; None (every other
    caller) reads the daily closes only. A depot the default scenario counts in the reserve
    carries `counts_to_reserve` (phase 10 D304). One of every page's shared reads (phase 10
    §7.23 (a) 3, D350), under the key §7.21 (b) gave it."""
    return plan_inputs.keep(
        conn,
        ("assets_overview", on, today),
        lambda c: _reserve_marked(c, _assets_with_cash(c, on, today)),
    )


def _reserve_marked(conn: Connection, seen: AssetsOverview) -> AssetsOverview:
    """`counts_to_reserve` on each account the default scenario's reserve set holds
    (rules.health.figures.reserve_set: only a depot the lever adds can be one here)."""
    from hausbuch.rules.health.figures import reserve_set
    from hausbuch.services.health import household_levers  # health reads this module

    lever = household_levers(conn).reserve_accounts
    if not lever.added:
        return seen
    counted = reserve_set(
        ((a.account_id, AccountKind(a.kind), False) for a in seen.accounts), lever
    )
    return seen.model_copy(
        update={
            "accounts": [
                a.model_copy(update={"counts_to_reserve": a.account_id in counted})
                for a in seen.accounts
            ]
        }
    )


def _assets_with_cash(conn: Connection, on: date, today: date | None) -> AssetsOverview:
    from hausbuch.services.net_worth import depot_cash  # net_worth reads this module

    seen = kept_positions(conn, on, MovementReads(conn), today)
    # phase 6 D708: an exchange's money in transit, beside its euros and coins, as a depot's
    cash = depot_cash(conn, on, exchanges=True, today=today)
    if not cash:
        return seen
    by_kind = dict(seen.by_kind)
    accounts = []
    for account in seen.accounts:
        lines = cash.pop(account.account_id, [])
        extra = sum((x.value_eur for x in lines if x.value_eur is not None), Decimal("0.00"))
        accounts.append(
            account.model_copy(update={"cash": lines, "total_eur": account.value_eur + extra})
        )
    # A depot with cash but no position on `on` (every fund sold) still shows its cash, an
    # exchange holding nothing yet its money in transit (D708).
    labels = (
        dict(
            conn.execute(
                select(account_table.c.id, account_table.c.label).where(
                    account_table.c.id.in_(list(cash))
                )
            ).all()
        )
        if cash
        else {}
    )
    for account_id, lines in cash.items():
        extra = sum((x.value_eur for x in lines if x.value_eur is not None), Decimal("0.00"))
        accounts.append(
            OverviewAccount(
                account_id=account_id,
                label=labels.get(account_id, ""),
                kind=(lines[0].account_kind or AccountKind.DEPOT).value,
                value_eur=Decimal("0.00"),
                cash=lines,
                total_eur=extra,
            )
        )
    added = sum((a.total_eur - a.value_eur for a in accounts), Decimal("0.00"))
    if added:
        by_kind[AssetKind.CASH.value] = by_kind.get(AssetKind.CASH.value, Decimal("0.00")) + added
    return seen.model_copy(
        update={"accounts": accounts, "by_kind": by_kind, "total_eur": seen.total_eur + added}
    )


def kept_positions(
    conn: Connection, on: date, movements: MovementReads, today: date | None
) -> AssetsOverview:
    """`assets_overview_with` as one of every page's shared reads (phase 10 §7.23 (a) 3,
    D350): kept per data version, the day, `on` and `today`; `movements` only shares a call's
    reads and is not part of the answer."""
    return plan_inputs.keep(
        conn,
        ("assets_positions", on, today),
        lambda c: assets_overview_with(c, on, movements, today=today),
    )


def assets_overview_with(
    conn: Connection, on: date, movements: MovementReads, today: date | None = None
) -> AssetsOverview:
    """`assets_overview` reading each depot's movements through `movements`."""
    a, m, acc = asset_table.c, movement_table.c, account_table.c
    accounts = conn.execute(
        select(acc.id, acc.label, acc.kind)
        .where(acc.kind.in_([k.value for k in ASSET_ACCOUNT_KINDS]))
        .order_by(acc.label, acc.id)
    ).all()
    if not accounts:
        return AssetsOverview(on=on, total_eur=Decimal("0.00"))
    # A wallet's read movements that wait for a person count nowhere below (16 Nov 2026).
    pending = waiting(conn, on)
    end = datetime.combine(on + timedelta(days=1), datetime.min.time(), UTC)
    units = conn.execute(
        select(m.account_id, m.asset_id, func.sum(m.quantity).label("units"))
        .where(
            m.account_id.in_([r.id for r in accounts]),
            m.status == MovementStatus.CONFIRMED.value,
            m.superseded_by.is_(None),
            m.occurred_at < end,
            # A spam token is hidden from Anlagen and the net worth, never priced (D187 (1)).
            m.asset_id.not_in(select(a.id).where(a.spam.is_(True))),
        )
        .group_by(m.account_id, m.asset_id)
    ).all()
    sums: dict[tuple[UUID, UUID], Decimal] = {(u.account_id, u.asset_id): u.units for u in units}
    exchanges = [r.id for r in accounts if r.kind == AccountKind.EXCHANGE.value]
    euro = conn.execute(
        select(a.id).where(
            a.kind == AssetKind.CASH.value, a.symbol == exchange_rules.EUR, a.chain.is_(None)
        )
    ).scalar()
    if exchanges and euro is not None:
        legs = conn.execute(
            select(m.account_id, func.sum(m.eur_amount).label("eur"))
            .where(
                m.account_id.in_(exchanges),
                m.kind.in_([k.value for k in exchange_rules.TRADE_KINDS]),
                m.eur_amount.is_not(None),
                m.status == MovementStatus.CONFIRMED.value,
                m.superseded_by.is_(None),
                m.occurred_at < end,
            )
            .group_by(m.account_id)
        ).all()
        for leg in legs:
            key = (leg.account_id, euro)
            sums[key] = sums.get(key, Decimal(0)) + leg.eur
    held = [
        SimpleNamespace(account_id=account_id, asset_id=asset_id, units=n)
        for (account_id, asset_id), n in sums.items()
        if n != 0
    ]
    asset_ids = {u.asset_id for u in held}
    assets = {
        r.id: r
        for r in conn.execute(
            select(a.id, a.kind, a.symbol, a.isin, a.name, a.currency).where(a.id.in_(asset_ids))
        )
    }
    prices = _latest_prices(conn, asset_ids, on, today)
    stored = stored_nav_sources(conn, asset_ids)
    by_account: dict[UUID, list[Any]] = defaultdict(list)
    for u in held:
        by_account[u.account_id].append(u)
    out_accounts: list[OverviewAccount] = []
    by_kind: dict[str, Decimal] = defaultdict(Decimal)
    stale = unvalued = 0
    reports = _depot_reports(
        conn, [r.id for r in accounts if r.kind == AccountKind.DEPOT.value], on
    )
    for account in accounts:
        bounds = (
            _depot_bounds(account.id, reports.get(account.id, []), movements)
            if account.kind == AccountKind.DEPOT.value
            else {}
        )
        positions = []
        for u in sorted(
            by_account.get(account.id, []),
            key=lambda u: (
                assets[u.asset_id].kind != AssetKind.CASH.value,
                assets[u.asset_id].name,
            ),
        ):
            asset = assets[u.asset_id]
            point = prices.get(u.asset_id)
            valued = valuation.value(
                Position(
                    account_id=account.id,
                    asset_id=u.asset_id,
                    units=u.units,
                    reconciled_through=bounds.get(u.asset_id),
                ),
                point,
                on,
                cash=_is_euro(asset),
            )
            kind = AssetKind(asset.kind)
            fund = _fund(kind, asset.isin, stored.get(u.asset_id))
            from_report = (
                point is not None
                and point.source is S.STATEMENT
                and kind in (AssetKind.ETF, AssetKind.STOCK)
                and fund is None
            )
            positions.append(
                OverviewPosition(
                    asset_id=u.asset_id,
                    kind=kind,
                    name=asset.name,
                    symbol=asset.symbol,
                    isin=asset.isin,
                    units=u.units,
                    price=None if valued.price is None else _label(valued.price, fund),
                    value_eur=valued.value_eur,
                    stale=valued.stale,
                    not_valued_reason=valued.not_valued_reason,
                    from_report=from_report,
                    reconciled_through=bounds.get(u.asset_id),
                )
            )
            if valued.value_eur is not None:
                by_kind[kind.value] += valued.value_eur
                stale += valued.stale
            else:
                unvalued += 1
        if positions:
            out_accounts.append(
                OverviewAccount(
                    account_id=account.id,
                    label=account.label,
                    kind=account.kind,
                    positions=positions,
                    value_eur=(
                        funds := sum(
                            (p.value_eur for p in positions if p.value_eur is not None),
                            Decimal("0.00"),
                        )
                    ),
                    total_eur=funds,
                )
            )
    return AssetsOverview(
        on=on,
        accounts=out_accounts,
        total_eur=sum(by_kind.values(), Decimal("0.00")),
        by_kind=dict(by_kind),
        stale_positions=stale,
        unvalued_positions=unvalued,
        waiting=pending,
    )


def etf_today(conn: Connection, on: date) -> EtfToday:
    """The Anlagen ETF tab at the newest daily price (phase 10 D280): `depot.etf_overview`'s
    funds and documents, each fund joined by account and asset to the Übersicht's position
    on `on` (`assets_overview`, the net worth's valuation, D167), whose units, price, value,
    stale marker, reason and report marker it copies; nothing is valued here. A fund the
    Übersicht does not hold on `on` keeps its row with no value: with the reason
    `valuation.not_valued` when its latest report disagrees with the bookings (a fund on
    the report with nothing booked), else none (a fund sold in full). An account's value is Σ of
    its valued rows, which is the Übersicht's value of that account, since every position
    the Übersicht holds on a depot is a row here (the ETF tab lists every asset with a
    confirmed movement)."""
    from hausbuch.services.etf_tab import distribution_years, document_counts, shares
    from hausbuch.services.net_worth import depot_cash  # net_worth reads this module

    # positions only: the net worth's own shared read on `on` (§7.30 (b), D405)
    seen = kept_positions(conn, on, MovementReads(conn), None)
    today = {(acc.account_id, p.asset_id): p for acc in seen.accounts for p in acc.positions}
    tab = plan_inputs.keep(conn, ("etf_overview",), etf_overview)  # §7.30 (b), D405
    cash = depot_cash(conn, on)
    # §7.28 (a): the funds' chosen sources and offers, each table read once for all of them
    fund_ids = {p.asset_id for account in tab.accounts for p in account.positions}
    chosen = chosen_sources(conn, fund_ids)
    stored_refs = stored_nav_sources(conn, fund_ids)
    on_exchange = exchange_ids(conn)

    def sources(position) -> dict:
        choice = chosen.get(position.asset_id)
        return {
            "price_source": choice,
            "price_sources": source_offers(
                position.name,
                position.isin,
                choice,
                stored_refs.get(position.asset_id),
                position.asset_id in on_exchange,
            ),
        }

    accounts = []
    for account in tab.accounts:
        rows = []
        for position in account.positions:
            match = today.get((account.account_id, position.asset_id))
            fields = position.model_dump()
            if match is None:
                # A fund the latest report lists while nothing is booked (or the bookings
                # disagree) is the net worth's „not valued“ line (D167 (c)), so its reason
                # is the same and the screen says „siehe Zu prüfen“; a fund sold in full
                # keeps its row with no value and no reason.
                reason = E.VALUATION_NOT_VALUED if position.reconciled is False else None
                rows.append(
                    EtfPositionToday(
                        **fields,
                        **sources(position),
                        not_valued_reason=reason,
                        report_difference_units=_difference(
                            position.units, position.expected_units
                        ),
                    )
                )
                continue
            fields["units"] = match.units
            value = match.value_eur
            rows.append(
                EtfPositionToday(
                    **fields,
                    **sources(position),
                    price=match.price,
                    value_today_eur=value,
                    gain_today_eur=(
                        None
                        if value is None or position.cost_eur is None
                        else value - position.cost_eur
                    ),
                    stale=match.stale,
                    not_valued_reason=match.not_valued_reason,
                    from_report=match.from_report,
                    report_difference_units=_difference(match.units, position.expected_units),
                )
            )
        funds = sum(
            (r.value_today_eur for r in rows if r.value_today_eur is not None), Decimal("0.00")
        )
        lines = cash.get(account.account_id, [])
        accounts.append(
            EtfAccountToday(
                account_id=account.account_id,
                label=account.label,
                positions=rows,
                value_eur=funds,
                cash=lines,
                total_eur=funds
                + sum((x.value_eur for x in lines if x.value_eur is not None), Decimal("0.00")),
            )
        )
    each, others = shares({a.account_id: a.total_eur for a in accounts})
    all_docs, unread, kinds, since, new = document_counts(conn, on)
    held_cash = [
        x.value_eur
        for a in accounts
        for x in a.cash
        if x.value_eur is not None and not x.in_transit and not x.paid_out
    ]
    return EtfToday(
        on=on,
        accounts=[a.model_copy(update={"share": each[a.account_id]}) for a in accounts],
        others_share=others,
        total_eur=sum((a.value_eur for a in accounts), Decimal("0.00")),
        documents=tab.documents,
        distributions=distribution_years(conn, on),
        documents_total=all_docs,
        documents_unread=unread,
        documents_by_kind=kinds,
        documents_new_since=since,
        documents_new=new,
        cash_total_eur=sum(held_cash, Decimal("0.00")) if held_cash else None,
    )


def _difference(units: Decimal, expected: Decimal | None) -> Decimal | None:
    """The units held beyond the report and the movements since it (33g frame 8b)."""
    return None if expected is None else units - expected


def source_offers(
    name: str,
    isin: str | None,
    chosen: str | None,
    stored: NavSource | None,
    exchange: bool,
) -> list[FundSourceOffer]:
    """§7.28 (a): a fund's offers on „Kursquelle wählen“ (rules/fund_sources) from what is
    stored, the registry and its name; no network call."""
    registry = fund_source(isin)
    found = offers(
        FundFacts(
            isin=isin,
            chosen=chosen,
            registry_issuer=registry.issuer if registry is not None else None,
            stored_issuer=stored.issuer if stored is not None and stored.isin == isin else None,
            exchange_stored=exchange,
            branded=[k for k, cls in ADAPTERS.items() if cls.names_brand(name)],
        ),
        list(ADAPTERS),
    )
    return [
        FundSourceOffer(key=k, name=ISSUER_NAMES.get(k, k), proposed=k == found.proposed)
        for k in found.keys
    ]


def _asset_row(
    row: Any,
    latest: PricePoint | None,
    stored: NavSource | None,
    exchange: bool = False,
    chosen: str | None = None,
) -> AssetRow:
    """`exchange`: an exchange_close row of the asset is stored (D264 (8)). A fund with
    no issuer source names Lang & Schwarz only once such a row is stored, never from its
    name alone: a fund the venue does not list would otherwise say it is fetched daily
    while no price ever comes."""
    kind = AssetKind(row.kind)
    ids = price_ids(row.symbol, row.coingecko_id, row.kraken_pair, chain=row.chain)
    fund = _fund(kind, row.isin, stored)
    etf = kind is AssetKind.ETF
    venue = lang_schwarz.VENUE_NAME if etf and fund is None and exchange else None
    if kind is AssetKind.CRYPTO:
        # A chain asset is also priced through its priced_as asset (phase 7 D180 (3)).
        has_source = ids.any or row.priced_as_asset_id is not None
    elif kind is AssetKind.CASH:
        has_source = True  # EUR is 1.0; other currencies by the ECB
    else:
        has_source = fund is not None or venue is not None or chosen is not None
    return AssetRow(
        id=row.id,
        kind=kind,
        name=row.name,
        symbol=row.symbol,
        chain=row.chain,
        contract_address=row.contract_address,
        priced_as_asset_id=row.priced_as_asset_id,
        spam=row.spam,
        isin=row.isin,
        currency=row.currency,
        coingecko_id=ids.coingecko_id if kind is AssetKind.CRYPTO else None,
        kraken_pair=ids.kraken_pair if kind is AssetKind.CRYPTO else None,
        issuer=fund.issuer if fund else None,
        price_venue=venue,
        has_source=has_source,
        latest_price=None if latest is None else _label(latest, fund),
        updated_at=row.updated_at,
        price_source=chosen if etf else None,
        price_sources=source_offers(row.name, row.isin, chosen, stored, exchange) if etf else [],
    )


def list_assets(conn: Connection, today: date) -> list[AssetRow]:
    rows = conn.execute(select(asset_table).order_by(asset_table.c.kind, asset_table.c.name)).all()
    latest = _latest_prices(conn, {r.id for r in rows}, today)
    stored = stored_nav_sources(conn)
    venue = exchange_ids(conn)
    chosen = chosen_sources(conn)
    return [
        _asset_row(r, latest.get(r.id), stored.get(r.id), r.id in venue, chosen.get(r.id))
        for r in rows
    ]


# --- commands -------------------------------------------------------------------------------


def update_asset(ctx: CommandContext, asset_id: UUID, body: AssetPatch) -> AssetRow:
    """The name, and a coin's own CoinGecko id or Kraken pair („Kursquelle wählen“): the
    next morning's price run fetches by them. A fund or a cash asset takes no ids (422
    asset.not_crypto); an ETF's issuer comes from the registry, else from the issuer's
    catalogue, found by the daily fetch (D174 amended 16 Nov 2026), never typed."""
    current = require_row(ctx.conn, asset_table, EntityType.ASSET, asset_id, for_update=True)
    requested = body.model_dump(exclude_unset=True)
    if "price_source" in requested:
        _choose_source(ctx, current, requested.pop("price_source"))
    if current.kind != AssetKind.CRYPTO.value and (
        requested.get("coingecko_id") or requested.get("kraken_pair")
    ):
        raise RuleError(E.ASSET_NOT_CRYPTO, "only a coin is priced by CoinGecko or Kraken")
    if "name" in requested and requested["name"] is None:
        del requested["name"]
    old = {name: getattr(current, name) for name in requested}
    changes = diff_changes(old, requested)
    if changes:
        ctx.conn.execute(
            update(asset_table)
            .where(asset_table.c.id == asset_id)
            .values(**requested, updated_at=ctx.now)
        )
        append_event(ctx, EventType.ASSET_UPDATED, asset_id, Updated(changes=changes))
    row = require_row(ctx.conn, asset_table, EntityType.ASSET, asset_id)
    latest = _latest_prices(ctx.conn, {asset_id}, ctx.now.astimezone(UTC).date()).get(asset_id)
    stored = stored_nav_sources(ctx.conn, [asset_id]).get(asset_id)
    exchange = asset_id in exchange_ids(ctx.conn)
    chosen = chosen_sources(ctx.conn, [asset_id]).get(asset_id)
    return _asset_row(row, latest, stored, exchange, chosen)


def _choose_source(ctx: CommandContext, current: Any, source: str | None) -> None:
    """§7.28 (a), D383: „Kursquelle wählen“ for a fund, one asset.price_source_chosen event
    (none when it equals the current choice). The next morning's run asks only that source."""
    if current.kind != AssetKind.ETF.value:
        raise RuleError(E.ASSET_NOT_FUND, "only a fund takes a chosen price source")
    if source is not None and source not in ADAPTERS and source != lang_schwarz.VENUE:
        raise RuleError(E.ASSET_PRICE_SOURCE_UNKNOWN, "no such issuer or venue")
    if chosen_sources(ctx.conn, [current.id]).get(current.id) == source:
        return
    append_event(
        ctx, EventType.ASSET_PRICE_SOURCE_CHOSEN, current.id, PriceSourceChosen(source=source)
    )


def record_price(ctx: CommandContext, asset_id: UUID, body: TypedPriceBody) -> AssetPriceRow:
    """„Kurs eintragen“: a `user` price, which wins on its own day (D167 amended 13 Nov
    2026: it replaces that day's fetched price, report or trade value, which the append-only
    table never corrects); a price of a later day wins over it."""
    current = require_row(ctx.conn, asset_table, EntityType.ASSET, asset_id)
    if _is_euro(current):
        raise RuleError(E.ASSET_IS_EURO, "the euro is 1.0")
    row = ctx.conn.execute(
        insert(price_table)
        .values(
            workspace_id=ctx.workspace_id,
            asset_id=asset_id,
            on=body.on,
            price_eur=body.price_eur,
            source=S.USER.value,
            fetched_at=ctx.now,
            raw={},
            created_at=ctx.now,
        )
        .returning(price_table.c.id, price_table.c.price_eur)
    ).one()
    append_event(
        ctx,
        EventType.ASSET_PRICE_RECORDED,
        asset_id,
        PriceRecorded(price_id=row.id, on=body.on, source=S.USER),
    )
    return AssetPriceRow(
        id=row.id,
        asset_id=asset_id,
        on=body.on,
        price_eur=row.price_eur,
        source=S.USER,
        fetched_at=ctx.now,
    )


# --- Zu prüfen ------------------------------------------------------------------------------


def _held(conn: Connection) -> list[Any]:
    a = asset_table.c
    # Held today: positive on some account. The fetch also prices an asset sold since for
    # its held days (D174 amended 20 Nov 2026); such an asset gets no card here.
    sums = held_subquery()
    return conn.execute(
        select(
            a.id,
            a.kind,
            a.symbol,
            a.isin,
            a.name,
            a.coingecko_id,
            a.kraken_pair,
            a.created_at,
            a.chain,
            a.priced_as_asset_id,
        )
        .join(sums, sums.c.asset_id == a.id)
        # Phase 7: a spam token is hidden, never a card (D187).
        .where(a.spam.is_(False))
        .order_by(a.name, a.id)
    ).all()


class _PriceFacts:
    """What the price cards ask of the price and report tables about the held assets, each
    read once for all of them and only when a card first asks (within one call; nothing is
    kept between calls)."""

    def __init__(self, conn: Connection, asset_ids: list[UUID]) -> None:
        self._conn = conn
        self._ids = asset_ids
        self._hand: dict[UUID, datetime] | None = None
        self._priced: set[UUID] | None = None
        self._reported: set[UUID] | None = None

    def priced_by_hand_since(self, asset_id: UUID, since: datetime) -> bool:
        """A price typed, traded or read from a statement, fetched at or after `since`."""
        if self._hand is None:
            p = price_table.c
            self._hand = {
                r.asset_id: r.fetched_at
                for r in self._conn.execute(
                    select(p.asset_id, func.max(p.fetched_at).label("fetched_at"))
                    .where(
                        p.asset_id.in_(self._ids),
                        p.source.in_([s.value for s in _HAND_SOURCES]),
                    )
                    .group_by(p.asset_id)
                )
            }
        latest = self._hand.get(asset_id)
        return latest is not None and latest >= since

    def any_price(self, asset_id: UUID) -> bool:
        if self._priced is None:
            p = price_table.c
            self._priced = set(
                self._conn.execute(
                    select(p.asset_id).where(p.asset_id.in_(self._ids)).distinct()
                ).scalars()
            )
        return asset_id in self._priced

    def in_any_report(self, asset_id: UUID) -> bool:
        if self._reported is None:
            h = holding_table.c
            self._reported = set(
                self._conn.execute(
                    select(h.asset_id)
                    .where(
                        h.asset_id.in_(self._ids),
                        h.source == HoldingSource.REPORT.value,
                        h.superseded_by.is_(None),
                    )
                    .distinct()
                ).scalars()
            )
        return asset_id in self._reported


def _last_run_at(conn: Connection) -> datetime | None:
    e = event_table.c
    return conn.execute(
        select(func.max(e.recorded_at)).where(e.type == EventType.WORKSPACE_PRICES_FETCHED.value)
    ).scalar_one()


_REPORT_SOURCES = (S.STATEMENT, S.ISSUER_NAV, S.EXCHANGE_CLOSE, S.USER)


def _report_day_rows(conn: Connection, asset_ids: list[UUID]) -> dict[UUID, list[Any]]:
    """Per fund the rows of the newest day a depot report priced it, of the sources
    valuation.report_gap reads (one query; never the fund's whole history)."""
    if not asset_ids:
        return {}
    p = price_table.c
    newest = (
        select(p.asset_id, func.max(p.on).label("on"))
        .where(p.source == S.STATEMENT.value, p.asset_id.in_(asset_ids))
        .group_by(p.asset_id)
        .subquery()
    )
    rows = conn.execute(
        select(p.asset_id, p.on, p.price_eur, p.source, p.fetched_at, p.document_id)
        .join(newest, and_(newest.c.asset_id == p.asset_id, newest.c.on == p.on))
        .where(p.source.in_([s.value for s in _REPORT_SOURCES]))
        .order_by(p.fetched_at, p.id)
    ).all()
    found: dict[UUID, list[Any]] = defaultdict(list)
    for row in rows:
        found[row.asset_id].append(row)
    return dict(found)


def _report_differs(
    conn: Connection, held: list[Any], stored: dict[UUID, NavSource]
) -> list[InboxItem]:
    """D264 (7): one card per held fund whose newest report day's issuer NAV, else Lang &
    Schwarz price, is more than 2 % from the report's price. Only alerts."""
    funds = [r for r in held if AssetKind(r.kind) is AssetKind.ETF]
    by_asset = _report_day_rows(conn, [r.id for r in funds])
    items: list[InboxItem] = []
    for row in funds:
        rows = by_asset.get(row.id)
        if not rows:
            continue
        points = [
            PricePoint(
                asset_id=r.asset_id,
                on=r.on,
                price_eur=r.price_eur,
                source=PriceSourceKind(r.source),
                fetched_at=r.fetched_at,
            )
            for r in rows
        ]
        gap = valuation.report_gap(points)
        if gap is None:
            continue
        report = [r for r in rows if r.source == S.STATEMENT.value][-1]  # the latest fetched
        if gap.source is S.ISSUER_NAV:
            fund = _fund(AssetKind.ETF, row.isin, stored.get(row.id))
            issuer = issuer_name(fund.issuer) if fund is not None else T("issuer.unknown")
            other = T("differs.nav", issuer=issuer)
            valued = T("differs.nav.valued", issuer=issuer)
        else:
            other = T("differs.exchange", venue=lang_schwarz.VENUE_NAME)
            valued = T("differs.exchange.valued")
        items.append(
            InboxItem(
                kind=InboxItemKind.PRICE_REPORT_DIFFERS,
                created_at=max(r.fetched_at for r in rows),
                reasoning=T(
                    "differs",
                    name=row.name,
                    day=i18n.day(gap.on),
                    report_price=price_texts.price(gap.report_price),
                    other=other,
                    price=price_texts.price(gap.price),
                    percent=price_texts.percent(gap.gap_percent),
                    valued=valued,
                ),
                question=T("differs.question"),
                asset_id=row.id,
                document_id=report.document_id,
            )
        )
    return items


def price_inbox_items(conn: Connection, now: datetime) -> list[InboxItem]:
    return price_inbox_section(conn, now).items


def price_inbox_section(conn: Connection, now: datetime) -> TimedItems:
    """The price cards, with the first moment the oldest price run read leaves the streak
    window (phase 10 §7.5 (b)): every fund's streak and notes are read from those runs, so
    the answer may change then. The other clock read, the first day of a failure streak,
    is a UTC day. `last_run or now` never takes `now`: both cards that use it need a run in
    the window (a note, a failed day). The window is counted in UTC: a Berlin-zoned `now`
    less 30 days is wall-clock arithmetic in Python, an hour off across a clock change."""
    now = now.astimezone(UTC)
    items: list[InboxItem] = []
    held = _held(conn)
    if not held:
        return TimedItems(items, None)
    window = timedelta(days=STREAK_WINDOW_DAYS)
    fetched = fetched_runs(conn, now - window)  # the newest first; every fund's streak reads them
    changes_at = leaves_window(fetched[-1].recorded_at, window) if fetched else None
    # The newest run of all is in the window when the window holds any.
    last_run = fetched[0].recorded_at if fetched else _last_run_at(conn)
    # D167 amended (c): a fund a depot's latest report lists while that report disagrees
    # gets no card of its own; the holdings card names the fix, which also prices the fund.
    in_reports = latest_report_agreement(conn)
    stored = stored_nav_sources(conn, [r.id for r in held])
    notes = fund_notes_from(fetched)  # the sources the recent runs asked (follow-ups B, C)
    facts = _PriceFacts(conn, [r.id for r in held])
    for row in held:
        kind = AssetKind(row.kind)
        if kind is AssetKind.CRYPTO:
            if row.priced_as_asset_id is not None:
                continue  # priced through its priced_as asset (phase 7 D180 (3))
            if price_ids(row.symbol, row.coingecko_id, row.kraken_pair, chain=row.chain).any:
                continue
            items.append(
                InboxItem(
                    kind=InboxItemKind.PRICE_NO_SOURCE,
                    created_at=row.created_at,
                    reasoning=T("coin.no_source", name=row.name),
                    question=T("coin.no_source.question"),
                    asset_id=row.id,
                )
            )
            continue
        if kind not in (AssetKind.ETF, AssetKind.STOCK):
            continue
        fund = _fund(kind, row.isin, stored.get(row.id))
        note = notes.get(row.id) if kind is AssetKind.ETF else None
        issuer = issuer_name(fund.issuer) if fund is not None else None
        if fund is None and note is not None:
            issuer = issuer_name(note.issuer)  # a catalogue reference no row stored yet (B)
        days = 0
        if kind is AssetKind.ETF:
            days = valuation.failed_days(failure_runs_from(fetched, row.id))
        if note is not None and note.currency and note.unconverted_since is not None:
            # Follow-up C: the file was read, but no ECB rate converts its currency.
            start = datetime.combine(note.unconverted_since, datetime.min.time(), UTC)
            if facts.priced_by_hand_since(row.id, start):
                continue
            priced = facts.any_price(row.id)
            items.append(
                InboxItem(
                    kind=InboxItemKind.PRICE_SOURCE_FAILED,
                    created_at=last_run or now,
                    reasoning=T(
                        "currency",
                        issuer=issuer,
                        name=row.name,
                        currency=note.currency,
                        value=T("value.older" if priced else "value.missing"),
                    ),
                    question=T("currency.question"),
                    asset_id=row.id,
                )
            )
            continue
        if fund is None and days > 0:
            # Follow-up B: the latest run asked an issuer and failed (only a fund it asked
            # an issuer for is ever a failed asset), so the card is D174's, never „keinen
            # Kurs“. An older note only names the issuer (review of PR #391).
            issuer = issuer or T("issuer.unknown")
        elif fund is None:
            if facts.any_price(row.id):
                continue  # „Kurs aus dem letzten Bericht“, no card (D174 (4))
            if in_reports.get(row.id) is False:
                continue  # the holdings card („Depotbericht stimmt nicht“) covers it
            if row.id in in_reports:
                report = T("report.silent")
            elif facts.in_any_report(row.id):
                report = T("report.stale")
            else:
                report = T("report.none")
            if issuer is not None:
                # An older run asked this issuer (a note), the latest did not fail it: the
                # issuer may well publish a price, so the card never says it does not.
                reasoning = T("fund.not_delivered", name=row.name, issuer=issuer, report=report)
            else:
                reasoning = T("fund.no_issuer", name=row.name, report=report)
            items.append(
                InboxItem(
                    kind=InboxItemKind.PRICE_NO_SOURCE,
                    created_at=row.created_at,
                    reasoning=reasoning,
                    question=T("fund.question"),
                    asset_id=row.id,
                )
            )
            continue
        if days < valuation.SOURCE_FAILED_AFTER_DAYS:
            continue
        first = now.astimezone(UTC).date() - timedelta(days=days - 1)
        if facts.priced_by_hand_since(row.id, datetime.combine(first, datetime.min.time(), UTC)):
            continue
        value = T("value.older" if facts.any_price(row.id) else "value.missing")
        items.append(
            InboxItem(
                kind=InboxItemKind.PRICE_SOURCE_FAILED,
                created_at=last_run or now,
                reasoning=T(
                    "failed",
                    name=row.name,
                    days=days,
                    issuer=issuer,
                    first=i18n.day(first),
                    value=value,
                ),
                question=T("failed.question"),
                asset_id=row.id,
            )
        )
    items += _report_differs(conn, held, stored)
    return TimedItems(items, changes_at)


__all__ = [
    "assets_overview_with",
    "assets_overview",
    "etf_today",
    "list_assets",
    "price_inbox_items",
    "price_inbox_section",
    "record_price",
    "update_asset",
]
