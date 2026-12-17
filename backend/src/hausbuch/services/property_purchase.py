"""Service layer for Haushalt › Hauskauf (property affordability, Bundesbank rates, refinancing).

All deterministic Decimal calculations live in `rules.mortgage_rates` and
`rules.property_affordability`. Reads household baseline from existing plan/health/net_worth
services and falls back cleanly on brand-new workspaces (<3 closed months or zero loans).
"""

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID

from sqlalchemy import Connection, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert

from hausbuch.db.tables import loan as loan_table
from hausbuch.db.tables import mortgage_rate_series as rate_table
from hausbuch.db.tables import property_ as property_table
from hausbuch.rules.errors import RuleError
from hausbuch.rules.mortgage_rates import (
    BUNDESBANK_SERIES,
    SERIES_ORDER,
    ParsedBundesbankSeries,
    load_fallback_rates,
    parse_bundesbank_csv,
)
from hausbuch.rules.property_affordability import (
    compute_home_affordability,
    compute_loan_refinancing,
    compute_rental_property,
    load_property_cost_rules,
)
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.enums import StateCode
from hausbuch.schemas.household import NetWorthClass
from hausbuch.schemas.loan import LoanTerms
from hausbuch.schemas.plan import HouseholdLevers, SurplusKey
from hausbuch.schemas.property_purchase import (
    BundeslandOption,
    HomeAffordabilityResult,
    HouseholdPurchaseSimulateRequest,
    HouseholdPurchaseSimulateResponse,
    HouseholdPurchaseView,
    LoanRefinancingResult,
    MortgageRatePoint,
    MortgageRatesBundle,
    MortgageRateSeriesView,
    MortgageSeriesKey,
    PurchaseHouseholdBaseline,
    RentalPropertyResult,
)

from .documents import LOCAL_TIME_ZONE
from .health import levers_one_off_codes
from .plan import _net_worth, _scenario, plan_parts
from .plan_inputs import PlanInputs
from .prices import http as price_http
from .prices.http import Fetch, SourceError, get, urllib_fetch

_DEFAULT_URLLIB_FETCH = urllib_fetch

ZERO = Decimal("0.00")
RATE_PLACES = Decimal("0.000001")
HISTORY_MONTHS = 24
STALE_AGE = timedelta(days=7)

DEFAULT_RENTAL_PRICE = Decimal("300000.00")
DEFAULT_RENTAL_COLD_RENT = Decimal("1150.00")
DEFAULT_RENTAL_EQUITY_CAP = Decimal("75000.00")
DEFAULT_EXTRA_REPAYMENT = Decimal("10000.00")

FETCH_TASK = "fetch_mortgage_rates"
LOCK = "mortgage_rates:fetch"
SOURCE_LABEL = "Deutsche Bundesbank (MFI-Zinsstatistik)"
_TERMS_FIELDS = tuple(LoanTerms.model_fields)


def _series_view(
    *,
    series_key: str,
    bundesbank_key: str,
    all_points: list[MortgageRatePoint],
    chart_periods: list[str],
) -> MortgageRateSeriesView:
    by_period = {p.period: p for p in all_points}
    chart_points = [by_period[p] for p in chart_periods if p in by_period]
    if not chart_points:
        chart_points = all_points[-HISTORY_MONTHS:]
    latest = all_points[-1]
    previous = all_points[-2] if len(all_points) >= 2 else None
    delta = (latest.rate - previous.rate).quantize(RATE_PLACES) if previous is not None else None
    return MortgageRateSeriesView(
        series_key=MortgageSeriesKey(series_key),
        bundesbank_key=bundesbank_key,
        latest_period=latest.period,
        latest_rate=latest.rate,
        previous_rate=None if previous is None else previous.rate,
        delta=delta,
        provisional=latest.provisional,
        points=chart_points,
    )


def _fallback_bundle() -> MortgageRatesBundle:
    fb = load_fallback_rates()
    common = sorted(
        set.intersection(*({p.period for p in fb.series[k].points} for k in SERIES_ORDER))
    )[-HISTORY_MONTHS:]
    views = []
    for key in SERIES_ORDER:
        parsed = fb.series[key]
        points = [
            MortgageRatePoint(period=p.period, rate=p.rate, provisional=p.provisional)
            for p in parsed.points
        ]
        views.append(
            _series_view(
                series_key=key,
                bundesbank_key=parsed.bundesbank_key,
                all_points=points,
                chart_periods=common,
            )
        )
    return MortgageRatesBundle(
        source=fb.source,
        is_fallback=True,
        as_of=fb.as_of,
        source_updated_at=fb.source_updated_at,
        fetched_at=None,
        series=views,
    )


def load_mortgage_rates(conn: Connection) -> MortgageRatesBundle:
    """Read workspace mortgage rate series from DB; fall back to verified YAML if missing."""
    rows = conn.execute(
        select(
            rate_table.c.series_key,
            rate_table.c.bundesbank_key,
            rate_table.c.period,
            rate_table.c.rate,
            rate_table.c.provisional,
            rate_table.c.source_updated_at,
            rate_table.c.fetched_at,
        ).order_by(rate_table.c.series_key, rate_table.c.period)
    ).all()
    if not rows:
        return _fallback_bundle()

    grouped: dict[str, list] = defaultdict(list)
    for row in rows:
        grouped[row.series_key].append(row)
    if any(key not in grouped for key in SERIES_ORDER):
        return _fallback_bundle()

    period_sets = [{r.period for r in grouped[key]} for key in SERIES_ORDER]
    common = sorted(set.intersection(*period_sets))[-HISTORY_MONTHS:]
    views: list[MortgageRateSeriesView] = []
    for key in SERIES_ORDER:
        series_rows = grouped[key]
        all_points = [
            MortgageRatePoint(period=r.period, rate=r.rate, provisional=r.provisional)
            for r in series_rows
        ]
        chart_periods = (
            common if len(common) >= 2 else [p.period for p in all_points[-HISTORY_MONTHS:]]
        )
        views.append(
            _series_view(
                series_key=key,
                bundesbank_key=series_rows[-1].bundesbank_key,
                all_points=all_points,
                chart_periods=chart_periods,
            )
        )

    as_of = max(v.latest_period for v in views)
    fetched_at = max(r.fetched_at for r in rows)
    source_updated_at = next(
        (r.source_updated_at for r in reversed(rows) if r.source_updated_at), None
    )
    return MortgageRatesBundle(
        source=SOURCE_LABEL,
        is_fallback=False,
        as_of=as_of,
        source_updated_at=source_updated_at,
        fetched_at=fetched_at,
        series=views,
    )


def _resolve_fetch(fetch: Fetch | None) -> Fetch:
    if fetch is not None:
        return fetch
    if urllib_fetch is not _DEFAULT_URLLIB_FETCH:
        return urllib_fetch
    return price_http.urllib_fetch


def download_mortgage_rates(*, fetch: Fetch | None = None) -> dict[str, ParsedBundesbankSeries]:
    """Fetch and parse all 3 Deutsche Bundesbank CSV series once; raises SourceError on failure."""
    active_fetch = _resolve_fetch(fetch)
    parsed: dict[str, ParsedBundesbankSeries] = {}
    for key in SERIES_ORDER:
        spec = BUNDESBANK_SERIES[key]
        raw = get(active_fetch, spec.url)
        try:
            text = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise SourceError("parse") from None
        try:
            parsed[key] = parse_bundesbank_csv(text, key)
        except ValueError:
            raise SourceError("parse") from None
    return parsed


def store_mortgage_rates(
    conn: Connection,
    workspace_id: UUID,
    parsed: Mapping[str, ParsedBundesbankSeries],
    *,
    now: datetime | None = None,
) -> None:
    """Atomically upsert parsed Bundesbank rate points into `mortgage_rate_series`."""
    fetched_at = now or datetime.now(UTC)
    values = [
        {
            "workspace_id": workspace_id,
            "series_key": series.series_key,
            "bundesbank_key": series.bundesbank_key,
            "period": point.period,
            "rate": point.rate,
            "provisional": point.provisional,
            "source_updated_at": series.source_updated_at,
            "fetched_at": fetched_at,
        }
        for key in SERIES_ORDER
        for series in (parsed[key],)
        for point in series.points
    ]
    if not values:
        return
    stmt = pg_insert(rate_table).values(values)
    stmt = stmt.on_conflict_do_update(
        index_elements=["workspace_id", "series_key", "period"],
        set_={
            "bundesbank_key": stmt.excluded.bundesbank_key,
            "rate": stmt.excluded.rate,
            "provisional": stmt.excluded.provisional,
            "source_updated_at": stmt.excluded.source_updated_at,
            "fetched_at": stmt.excluded.fetched_at,
        },
    )
    conn.execute(stmt)


def refresh_mortgage_rates(
    conn: Connection,
    *,
    fetch: Fetch | None = None,
    now: datetime | None = None,
    workspace_id: UUID | None = None,
) -> MortgageRatesBundle:
    """Download fresh Bundesbank CSVs, upsert into `mortgage_rate_series`, and return bundle."""
    parsed = download_mortgage_rates(fetch=fetch)
    ws_id = (
        workspace_id
        if workspace_id is not None
        else conn.execute(select(func.current_workspace_id())).scalar_one()
    )
    store_mortgage_rates(conn, ws_id, parsed, now=now)
    return load_mortgage_rates(conn)


def mortgage_rates_due(conn: Connection, today: date, *, now: datetime | None = None) -> bool:
    """True when no rows exist (or a series is missing), or newest `fetched_at` is > 7 days old
    AND newest `period` is older than the previous calendar month."""
    rows = conn.execute(
        select(
            rate_table.c.series_key,
            func.max(rate_table.c.fetched_at).label("max_fetched"),
            func.max(rate_table.c.period).label("max_period"),
        ).group_by(rate_table.c.series_key)
    ).all()
    if len(rows) < len(SERIES_ORDER):
        return True

    max_fetched = max(r.max_fetched for r in rows)
    oldest_latest_period = min(r.max_period for r in rows)
    if today.month == 1:
        prev_month = f"{today.year - 1:04d}-12"
    else:
        prev_month = f"{today.year:04d}-{today.month - 1:02d}"

    if now is not None:
        age_over_7_days = (now - max_fetched) > STALE_AGE
    else:
        age_over_7_days = (today - max_fetched.astimezone(LOCAL_TIME_ZONE).date()) > STALE_AGE
    return age_over_7_days and oldest_latest_period < prev_month


def _rent_from_saved_budget(levers: HouseholdLevers) -> Decimal:
    if levers.budget is None:
        return ZERO
    fixed_rent = sum(
        (f.monthly for f in levers.budget.kept_fixed if f.category is AllocationCategory.HH_RENT),
        ZERO,
    )
    amount_rent = levers.budget.amounts.get(AllocationCategory.HH_RENT, ZERO)
    return fixed_rent + amount_rent


def _load_baseline(conn: Connection, today: date) -> PurchaseHouseholdBaseline:
    inputs = PlanInputs(conn, today)
    row = _scenario(conn, None, inputs)
    levers = HouseholdLevers() if row is None else row.levers
    codes = levers_one_off_codes(levers)
    reads = inputs.ended_reads(codes)
    plan, parts = plan_parts(conn, today, row, levers, reads, inputs)
    now_nw = _net_worth(inputs, today)
    liquid_assets = sum(
        (
            now_nw.by_class.get(cls, ZERO)
            for cls in (NetWorthClass.BANK, NetWorthClass.DEPOT, NetWorthClass.CRYPTO)
        ),
        ZERO,
    )
    saved_rent = _rent_from_saved_budget(levers)

    if parts is not None and plan.reserve is not None:
        reserve_target = plan.reserve.target
        liquid_equity = max(ZERO, liquid_assets - reserve_target)
        monthly_net_income = (
            plan.surplus.amount(SurplusKey.MEAN_INCOME) if plan.surplus is not None else ZERO
        )
        monthly_free_cash = (
            plan.surplus.amount(SurplusKey.FREE_CASH) if plan.surplus is not None else ZERO
        )
        current_rent = (
            saved_rent if saved_rent > ZERO else parts.means.get(AllocationCategory.HH_RENT, ZERO)
        )
        has_enough_months = any(
            m.private_income > ZERO or m.regular_spending > ZERO for m in parts.months
        )
    else:
        reserve_target = ZERO
        liquid_equity = max(ZERO, liquid_assets - reserve_target)
        monthly_net_income = ZERO
        monthly_free_cash = ZERO
        current_rent = saved_rent
        has_enough_months = False

    return PurchaseHouseholdBaseline(
        liquid_equity=liquid_equity,
        reserve_target=reserve_target,
        monthly_net_income=monthly_net_income,
        monthly_free_cash=monthly_free_cash,
        current_rent=current_rent,
        depot_return_assumption=levers.value_change.depot,
        has_enough_months=has_enough_months,
    )


def _load_active_loans(conn: Connection) -> list[tuple[UUID, str, UUID, str, LoanTerms]]:
    p, ln = property_table.c, loan_table.c
    rows = conn.execute(
        select(
            p.id.label("property_id"),
            p.label.label("property_label"),
            ln.id.label("loan_id"),
            ln.lender,
            *(getattr(ln, field) for field in _TERMS_FIELDS),
        )
        .select_from(loan_table.join(property_table, ln.property_id == p.id))
        .where(p.ownership_ended_on.is_(None))
        .order_by(p.label, ln.disbursed_on, ln.id)
    ).all()
    out: list[tuple[UUID, str, UUID, str, LoanTerms]] = []
    for row in rows:
        mapping = dict(row._mapping)
        terms = LoanTerms.model_validate({field: mapping[field] for field in _TERMS_FIELDS})
        out.append((row.property_id, row.property_label, row.loan_id, row.lender, terms))
    return out


def _series_rate(bundle: MortgageRatesBundle, selected: MortgageSeriesKey) -> Decimal:
    for item in bundle.series:
        if item.series_key is selected:
            return item.latest_rate
    return bundle.series[0].latest_rate


def _compute_all(
    conn: Connection,
    today: date,
    *,
    baseline: PurchaseHouseholdBaseline,
    rates: MortgageRatesBundle,
    state_code: StateCode,
    selected_series: MortgageSeriesKey,
    interest_rate: Decimal | None,
    initial_repayment_rate: Decimal,
    include_broker: bool,
    include_current_rent: bool,
    equity_override: Decimal | None,
    monthly_budget_override: Decimal | None,
    home_purchase_price_override: Decimal | None,
    rental_purchase_price: Decimal,
    rental_monthly_cold_rent: Decimal,
    rental_equity_override: Decimal | None,
    extra_repayment: Decimal,
    refinancing_market_rate: Decimal | None,
) -> tuple[HomeAffordabilityResult, RentalPropertyResult, list[LoanRefinancingResult]]:
    rules = load_property_cost_rules()
    effective_rate = (
        interest_rate if interest_rate is not None else _series_rate(rates, selected_series)
    )
    market_rate = refinancing_market_rate if refinancing_market_rate is not None else effective_rate
    home_equity = baseline.liquid_equity if equity_override is None else equity_override
    rental_equity = (
        min(baseline.liquid_equity, DEFAULT_RENTAL_EQUITY_CAP)
        if rental_equity_override is None
        else rental_equity_override
    )

    home_raw = compute_home_affordability(
        equity=home_equity,
        monthly_net_income=baseline.monthly_net_income,
        monthly_free_cash=baseline.monthly_free_cash,
        current_rent=baseline.current_rent,
        state_code=state_code,
        interest_rate=effective_rate,
        initial_repayment_rate=initial_repayment_rate,
        include_broker=include_broker,
        include_current_rent=include_current_rent,
        purchase_price_override=home_purchase_price_override,
        monthly_budget_override=monthly_budget_override,
        rules=rules,
    )
    rental_raw = compute_rental_property(
        purchase_price=rental_purchase_price,
        monthly_cold_rent=rental_monthly_cold_rent,
        equity=rental_equity,
        state_code=state_code,
        interest_rate=effective_rate,
        initial_repayment_rate=initial_repayment_rate,
        include_broker=include_broker,
        rules=rules,
    )
    refinancing: list[LoanRefinancingResult] = []
    for prop_id, prop_label, loan_id, lender, terms in _load_active_loans(conn):
        try:
            refi_raw = compute_loan_refinancing(
                loan_terms=terms,
                property_label=prop_label,
                property_id=prop_id,
                loan_id=loan_id,
                lender=lender,
                today=today,
                market_rate=market_rate,
                extra_repayment=extra_repayment,
                depot_return_rate=baseline.depot_return_assumption,
            )
        except RuleError:
            continue
        if refi_raw.current_balance <= ZERO:
            continue
        refinancing.append(LoanRefinancingResult(**asdict(refi_raw)))

    return (
        HomeAffordabilityResult(**asdict(home_raw)),
        RentalPropertyResult(**asdict(rental_raw)),
        refinancing,
    )


def get_household_purchase(conn: Connection, today: date) -> HouseholdPurchaseView:
    """Return baseline, Bundesbank rate bundle, Bundesland list, and default simulations."""
    rules = load_property_cost_rules()
    baseline = _load_baseline(conn, today)
    rates = load_mortgage_rates(conn)
    selected = MortgageSeriesKey.FIVE_TO_TEN_YEARS
    home, rental, refinancing = _compute_all(
        conn,
        today,
        baseline=baseline,
        rates=rates,
        state_code=rules.default_state,
        selected_series=selected,
        interest_rate=None,
        initial_repayment_rate=rules.initial_repayment_rate,
        include_broker=True,
        include_current_rent=True,
        equity_override=None,
        monthly_budget_override=None,
        home_purchase_price_override=None,
        rental_purchase_price=DEFAULT_RENTAL_PRICE,
        rental_monthly_cold_rent=DEFAULT_RENTAL_COLD_RENT,
        rental_equity_override=None,
        extra_repayment=DEFAULT_EXTRA_REPAYMENT,
        refinancing_market_rate=None,
    )
    states = [
        BundeslandOption(code=rule.code, name=rule.name, transfer_tax_rate=rule.transfer_tax_rate)
        for rule in sorted(rules.states.values(), key=lambda item: item.name)
    ]
    return HouseholdPurchaseView(
        baseline=baseline,
        rates=rates,
        states=states,
        default_state=rules.default_state,
        selected_series=selected,
        max_income_share=rules.max_income_share,
        preferred_ltv=rules.preferred_ltv,
        home=home,
        rental=rental,
        refinancing=refinancing,
    )


def simulate_household_purchase(
    conn: Connection, today: date, req: HouseholdPurchaseSimulateRequest
) -> HouseholdPurchaseSimulateResponse:
    """Recompute Eigenheim, Kapitalanlage, and Refinancing/Sondertilgung for interactive inputs."""
    baseline = _load_baseline(conn, today)
    rates = load_mortgage_rates(conn)
    home, rental, refinancing = _compute_all(
        conn,
        today,
        baseline=baseline,
        rates=rates,
        state_code=req.state_code,
        selected_series=req.selected_series,
        interest_rate=req.interest_rate,
        initial_repayment_rate=req.initial_repayment_rate,
        include_broker=req.include_broker,
        include_current_rent=req.include_current_rent,
        equity_override=req.equity_override,
        monthly_budget_override=req.monthly_budget_override,
        home_purchase_price_override=req.home_purchase_price_override,
        rental_purchase_price=req.rental_purchase_price,
        rental_monthly_cold_rent=req.rental_monthly_cold_rent,
        rental_equity_override=req.rental_equity_override,
        extra_repayment=req.extra_repayment,
        refinancing_market_rate=req.refinancing_market_rate,
    )
    return HouseholdPurchaseSimulateResponse(home=home, rental=rental, refinancing=refinancing)
