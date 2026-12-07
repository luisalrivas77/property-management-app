"""Assets and their prices (docs/phases/phase-6.md D167, D174, §12, §13; phase 6 step 5b).

- GET /assets/overview?on=: the Anlagen Übersicht tab (mockup 09): per depot, exchange and
  wallet account its positions on `on` (today, Berlin time, by default) with units, the
  price, its source and day, the value, the stale marker and „Kurs aus dem letzten Bericht“.
- GET /assets/performance: each portfolio's gain since the start and its yearly return, and the
  ETF, Krypto and Anlagen totals (phase 10 §7.6, services/portfolio_performance.py), with the
  ETF's and Krypto's Plan row (phase 10 §7.14, services/kind_plan.py).
- GET /assets: every asset with how it is priced (`has_source` false: „Kursquelle wählen“)
  and its latest price.
- PATCH /assets/{id}: the name, and a coin's CoinGecko id and Kraken pair. 422
  asset.not_crypto for ids on a fund or a cash asset.
- POST /assets/{id}/prices: a typed price (source user, „Kurs eintragen“). 422 asset.is_euro.
- GET /assets/price-preview?units=&price=: the price box's „= … €“ (phase 10 §7.28 (b), D384),
  units × price half-up to the cent; reads and stores nothing.

GET /assets/etf (the ETF tab) stays in routes/accounts.py, where step 4 put it.
"""

from datetime import date, datetime
from uuid import UUID

from hausbuch.rules.valuation import units_value
from hausbuch.schemas.household import AssetPatch, PriceEur, Quantity
from hausbuch.schemas.portfolio import AssetsPerformance
from hausbuch.schemas.prices import (
    AssetPriceRow,
    AssetRow,
    AssetsOverview,
    PricePreview,
    TypedPriceBody,
)
from hausbuch.services.documents import LOCAL_TIME_ZONE
from hausbuch.services.kind_plan import assets_performance_with_plans
from hausbuch.services.prices import overview
from hausbuch.services.todo_texts import english

from ..deps import Cmd, domain_router

router = domain_router()


def _today() -> date:
    return datetime.now(LOCAL_TIME_ZONE).date()


@router.get("/assets/overview")
def assets_overview(cmd: Cmd, on: date | None = None) -> AssetsOverview:
    """Valued on read from the stored prices; every figure names its source and day."""
    today = _today()  # D291: a price read on demand values today only
    return english(cmd.read(overview.assets_overview, on or today, today=today))


@router.get("/assets/performance")
def assets_performance_read(cmd: Cmd) -> AssetsPerformance:
    """Today's (Berlin) figures; every payment names the rows it was read from."""
    return cmd.read(assets_performance_with_plans, _today())


@router.get("/assets/price-preview")
def asset_price_preview(units: Quantity, price: PriceEur, cmd: Cmd) -> PricePreview:
    """The price box's „= … €“: units × price, half-up to the cent (rules/valuation)."""
    return PricePreview(value_eur=units_value(units, price))


@router.get("/assets")
def assets_list(cmd: Cmd) -> list[AssetRow]:
    return cmd.read(overview.list_assets, _today())


@router.patch("/assets/{asset_id}")
def asset_update(asset_id: UUID, body: AssetPatch, cmd: Cmd) -> AssetRow:
    """„Kursquelle wählen“: the next price fetch (from 07:00 UTC) prices the coin by these ids."""
    return cmd.run(overview.update_asset, asset_id, body)


@router.post("/assets/{asset_id}/prices", status_code=201)
def asset_price_record(asset_id: UUID, body: TypedPriceBody, cmd: Cmd) -> AssetPriceRow:
    """„Kurs eintragen“: wins on its own day (D167 amended 13 Nov 2026)."""
    return cmd.run(overview.record_price, asset_id, body)
