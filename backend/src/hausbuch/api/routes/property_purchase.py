"""Haushalt › Hauskauf endpoints: baseline view, interactive simulation, Bundesbank refresh."""

from collections.abc import Mapping
from datetime import date, datetime

from hausbuch.rules.mortgage_rates import ParsedBundesbankSeries
from hausbuch.schemas.api import ErrorKind
from hausbuch.schemas.property_purchase import (
    HouseholdPurchaseSimulateRequest,
    HouseholdPurchaseSimulateResponse,
    HouseholdPurchaseView,
    MortgageRatesBundle,
)
from hausbuch.services.context import CommandContext
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.prices.http import SourceError
from hausbuch.services.property_purchase import (
    download_mortgage_rates,
    get_household_purchase,
    load_mortgage_rates,
    simulate_household_purchase,
    store_mortgage_rates,
)

from ..deps import Cmd, domain_router
from ..errors import ApiError

router = domain_router()
MORTGAGE_RATES_FETCH_FAILED = "mortgage_rates.fetch_failed"


def _today() -> date:
    return datetime.now(LOCAL_TIME_ZONE).date()


def _store_and_load_rates_cmd(
    ctx: CommandContext, parsed: Mapping[str, ParsedBundesbankSeries]
) -> MortgageRatesBundle:
    store_mortgage_rates(ctx.conn, ctx.workspace_id, parsed, now=ctx.now)
    return load_mortgage_rates(ctx.conn)


@router.get("/household-purchase")
def household_purchase_get(cmd: Cmd) -> HouseholdPurchaseView:
    """Read household baseline, Bundesbank mortgage-rate series, and initial calculations."""
    return cmd.read(get_household_purchase, _today())


@router.post("/household-purchase/simulate")
def household_purchase_simulate(
    body: HouseholdPurchaseSimulateRequest, cmd: Cmd
) -> HouseholdPurchaseSimulateResponse:
    """Compute Eigenheim affordability, Kapitalanlage cashflow, and refinancing/Sondertilgung."""
    return cmd.read(simulate_household_purchase, _today(), body)


@router.post("/household-purchase/rates/refresh")
def household_purchase_rates_refresh(cmd: Cmd) -> MortgageRatesBundle:
    """Fetch fresh Bundesbank MFI CSVs outside the DB transaction and persist per workspace."""
    try:
        parsed = download_mortgage_rates()
    except SourceError as exc:
        raise ApiError(
            502,
            ErrorKind.INVALID,
            "Die Bauzinsen der Deutschen Bundesbank konnten gerade nicht geladen werden.",
            code=MORTGAGE_RATES_FETCH_FAILED,
            codes=[MORTGAGE_RATES_FETCH_FAILED],
        ) from exc
    return cmd.run(_store_and_load_rates_cmd, parsed)
