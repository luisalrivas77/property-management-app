"""Haushalt › Hauskauf endpoints: baseline view, interactive simulation, Bundesbank refresh."""

from datetime import date, datetime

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
    get_household_purchase,
    refresh_mortgage_rates,
    simulate_household_purchase,
)

from ..deps import Cmd, domain_router
from ..errors import ApiError

router = domain_router()
MORTGAGE_RATES_FETCH_FAILED = "mortgage_rates.fetch_failed"


def _today() -> date:
    return datetime.now(LOCAL_TIME_ZONE).date()


def _refresh_cmd(ctx: CommandContext) -> MortgageRatesBundle:
    return refresh_mortgage_rates(ctx.conn, now=ctx.now, workspace_id=ctx.workspace_id)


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
    """Fetch fresh Deutsche Bundesbank MFI mortgage-rate CSVs and persist them per workspace."""
    try:
        return cmd.run(_refresh_cmd)
    except SourceError as exc:
        raise ApiError(
            502,
            ErrorKind.INVALID,
            "Die Bauzinsen der Deutschen Bundesbank konnten gerade nicht geladen werden.",
            code=MORTGAGE_RATES_FETCH_FAILED,
            codes=[MORTGAGE_RATES_FETCH_FAILED],
        ) from exc
