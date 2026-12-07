"""Assets from the registry and the price sources each one has (docs/phases/phase-6.md D167
(1), D174 (2)).

- `asset_for_symbol`: the workspace's asset of a symbol, created on first sight; a registry
  coin gets its name and its CoinGecko id and Kraken pair, a currency code is a cash asset.
  A symbol names an off-chain asset only (`chain IS NULL`): a chain asset's symbol is a label
  a spam token may copy (phase 7 D180 amended, §15.1 item 10), so a lookup by symbol never
  meets one.
- `cash_asset`: the cash asset of a currency, where the ECB rates are stored.
- `price_ids` and `fund_source`: how an asset is priced. The asset row's own ids win (a
  person may set them, PATCH /assets/{id}); otherwise the registry's. An ETF is priced by its
  issuer's adapter when the registry names one with a fund reference. A chain asset never
  takes the registry's coin ids by its symbol (a lookalike reading „USDC“ is not USDC, D187):
  only its own ids, or its `priced_as` asset's rows (D180 (3)).
- `chosen_sources` (phase 10 §7.28 (a), D383): per fund the price source the household
  chose, the latest `asset.price_source_chosen` event's (an issuer adapter, `ls_tc`, or none
  for the automatic lookup below). Read from the append-only event log; no column holds it.
- `nav_source` and `stored_nav_sources` (D174 amended 16 Nov 2026): a fund the registry does
  not list is priced by the issuer whose catalogue named its ISIN (services.prices.fetch).
  That reference is kept in the workspace's own data, the `raw` of the fund's issuer_nav
  price rows (`issuer`, `fund_ref`), never in the repository, so the household's funds stay
  out of it; the registry, the whole public universe of quirion, stays the seed and wins.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection, insert, select

from hausbuch.db.tables import asset as asset_table
from hausbuch.db.tables import event as event_table
from hausbuch.db.tables import price as price_table
from hausbuch.rules.household.assets import FundEntry, registry
from hausbuch.schemas.events import AssetRecorded, EventType
from hausbuch.schemas.household import AssetKind
from hausbuch.schemas.prices import PriceSourceKind
from hausbuch.services.context import CommandContext
from hausbuch.services.events import append_event

from .issuer_nav import ADAPTERS

CASH_CODES = frozenset({"EUR", "USD", "GBP", "CHF"})  # the cash assets a price may be in
CASH_NAMES = {
    "EUR": "Euro",
    "USD": "US-Dollar",
    "GBP": "Britisches Pfund",
    "CHF": "Schweizer Franken",
}


@dataclass(frozen=True)
class PriceIds:
    coingecko_id: str | None
    kraken_pair: str | None

    @property
    def any(self) -> bool:
        return self.coingecko_id is not None or self.kraken_pair is not None


def price_ids(
    symbol: str | None,
    coingecko_id: str | None,
    kraken_pair: str | None,
    *,
    chain: str | None = None,
) -> PriceIds:
    """A crypto asset's ids: its own row's, else the registry's for its symbol; a chain
    asset's own only."""
    coin = registry().coin(symbol) if symbol and chain is None else None
    return PriceIds(
        coingecko_id=coingecko_id or (coin.coingecko_id if coin else None),
        kraken_pair=kraken_pair or (coin.kraken_pair if coin else None),
    )


def fund_source(isin: str | None) -> FundEntry | None:
    """The registry entry of an ETF whose issuer has an adapter and a fund reference."""
    fund = registry().fund(isin) if isin else None
    if fund is None or fund.fund_ref is None or fund.issuer not in ADAPTERS:
        return None
    return fund


@dataclass(frozen=True)
class NavSource:
    """A fund's issuer and reference found in the issuer's catalogue (not the registry)."""

    issuer: str
    fund_ref: str
    isin: str


FundSource = FundEntry | NavSource


def chosen_sources(conn: Connection, asset_ids: Iterable[UUID] | None = None) -> dict[UUID, str]:
    """Per fund its chosen price source (§7.28 (a)): the latest asset.price_source_chosen
    event's `source`; a fund whose latest choice is „Automatisch“ (None) is left out."""
    e = event_table.c
    query = (
        select(e.entity_id, e.payload["source"].astext)
        .where(
            e.entity_type == "asset",
            e.type == EventType.ASSET_PRICE_SOURCE_CHOSEN.value,
        )
        .order_by(e.entity_id, e.seq.desc())
        .distinct(e.entity_id)
    )
    if asset_ids is not None:
        query = query.where(e.entity_id.in_(list(asset_ids)))
    return {asset_id: source for asset_id, source in conn.execute(query) if source}


def stored_nav_sources(
    conn: Connection, asset_ids: Iterable[UUID] | None = None
) -> dict[UUID, NavSource]:
    """Per asset the issuer and reference of its latest issuer_nav row that names them."""
    p, a = price_table.c, asset_table.c
    query = (
        select(p.asset_id, a.isin, p.raw["issuer"].astext, p.raw["fund_ref"].astext)
        .join(asset_table, a.id == p.asset_id)
        .where(
            p.source == PriceSourceKind.ISSUER_NAV.value,
            p.raw.has_key("issuer"),
            p.raw.has_key("fund_ref"),
        )
        .order_by(p.asset_id, p.on.desc(), p.created_at.desc())
        .distinct(p.asset_id)
    )
    if asset_ids is not None:
        query = query.where(p.asset_id.in_(list(asset_ids)))
    return {
        asset_id: NavSource(issuer=issuer, fund_ref=ref, isin=isin)
        for asset_id, isin, issuer, ref in conn.execute(query)
        if isin and issuer in ADAPTERS and ref
    }


def nav_source(
    registry_fund: FundEntry | None, isin: str | None, stored: NavSource | None
) -> FundSource | None:
    """How a fund is priced: its registry entry (`fund_source(isin)`, passed in) first, else
    the reference stored from the issuer's catalogue."""
    if registry_fund is not None:
        return registry_fund
    if stored is not None and isin and stored.isin == isin and stored.issuer in ADAPTERS:
        return stored
    return None


def _create(ctx: CommandContext, values: dict) -> UUID:
    asset_id = ctx.conn.execute(
        insert(asset_table)
        .values(workspace_id=ctx.workspace_id, created_at=ctx.now, updated_at=ctx.now, **values)
        .returning(asset_table.c.id)
    ).scalar_one()
    append_event(
        ctx,
        EventType.ASSET_CREATED,
        asset_id,
        AssetRecorded(
            kind=values["kind"], symbol=values.get("symbol"), isin=None, name=values["name"]
        ),
    )
    return asset_id


def _by_symbol(conn: Connection, symbol: str) -> UUID | None:
    a = asset_table.c
    return conn.execute(
        select(a.id).where(a.symbol == symbol, a.chain.is_(None))
    ).scalar_one_or_none()


def cash_asset(ctx: CommandContext, code: str) -> UUID:
    """The cash asset of a currency (kind cash, symbol = the code), created on first use."""
    found = _by_symbol(ctx.conn, code)
    if found is not None:
        return found
    return _create(
        ctx,
        {
            "kind": AssetKind.CASH.value,
            "symbol": code,
            "name": CASH_NAMES.get(code, code),
            "currency": code,
        },
    )


def asset_for_symbol(ctx: CommandContext, symbol: str) -> UUID:
    """The asset of a symbol as an exchange export names it, created on first sight: a
    currency code is cash; a registry coin carries its name and price ids; any other symbol
    is a crypto asset without a price source (the to-do „Kursquelle wählen“)."""
    symbol = symbol.strip().upper()
    if symbol in CASH_CODES:
        return cash_asset(ctx, symbol)
    found = _by_symbol(ctx.conn, symbol)
    if found is not None:
        return found
    coin = registry().coin(symbol)
    return _create(
        ctx,
        {
            "kind": AssetKind.CRYPTO.value,
            "symbol": symbol,
            "name": coin.name if coin else symbol,
            "coingecko_id": coin.coingecko_id if coin else None,
            "kraken_pair": coin.kraken_pair if coin else None,
        },
    )
