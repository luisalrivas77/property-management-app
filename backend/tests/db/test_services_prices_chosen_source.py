"""A fund's price source chosen by the household (docs/phases/phase-10.md §7.28 (a), D383), as
hausbuch_app under RLS: the choice stored as an event and read back with the offers, the daily
fetch asking only the chosen source, a chosen source that does not know the fund a failed
fetch, and „Automatisch“ restoring the D174/D264 lookup. Invented ISINs and the synthetic
samples of fixtures/phase6/samples/ only."""

from datetime import date, timedelta

import pytest
from db.test_services_prices_fund_nav import (
    ACTOR,
    FIRST,
    ISHARES_ISIN,
    NOW,
    OTHER_ISIN,
    SPDR_ISIN,
    Recorded,
    _cards,
    _nav_rows,
    _unlisted_funds,
)
from sqlalchemy import func, select

from hausbuch.db.tables import event as event_table
from hausbuch.rules.errors import ASSET_NOT_FUND, ASSET_PRICE_SOURCE_UNKNOWN, RuleError
from hausbuch.schemas.api import InboxItemKind
from hausbuch.schemas.events import EventType
from hausbuch.schemas.household import AssetPatch
from hausbuch.schemas.prices import PriceSourceKind
from hausbuch.services.prices import overview as prices_overview
from hausbuch.services.prices.assets import asset_for_symbol, chosen_sources
from hausbuch.services.prices.fetch import Sources, run_workspace

pytestmark = pytest.mark.db
TODAY = date(2026, 6, 27)


def _choose(run, ws, asset_id, source):
    return run(
        ws, prices_overview.update_asset, asset_id, AssetPatch(price_source=source), now=FIRST
    )


def _chosen_events(read, ws) -> int:
    def query(conn):
        e = event_table.c
        return conn.execute(
            select(func.count()).where(e.type == EventType.ASSET_PRICE_SOURCE_CHOSEN.value)
        ).scalar_one()

    return read(ws, query)


def test_the_choice_is_an_event_read_back_with_the_offers(run, read, fresh_workspaces):
    ws, other = fresh_workspaces
    ids = _unlisted_funds(run, ws)
    fund = ids[OTHER_ISIN]
    before = {r.id: r for r in read(ws, prices_overview.list_assets, TODAY)}[fund]
    assert before.price_source is None
    # Named Xtrackers: the proposal is that issuer, the exchange last.
    assert before.price_sources[0].key == "xtrackers" and before.price_sources[0].proposed
    assert before.price_sources[-1].key == "ls_tc"
    assert sum(o.proposed for o in before.price_sources) == 1

    row = _choose(run, ws, fund, "ls_tc")
    assert row.price_source == "ls_tc" and row.has_source is True
    assert row.price_sources[0].key == "ls_tc" and row.price_sources[0].name == "Lang & Schwarz"
    assert _chosen_events(read, ws) == 1
    _choose(run, ws, fund, "ls_tc")  # the same choice again writes nothing
    assert _chosen_events(read, ws) == 1
    assert read(ws, chosen_sources) == {fund: "ls_tc"}
    assert read(other, chosen_sources) == {}  # RLS

    _choose(run, ws, fund, None)  # „Automatisch“
    assert _chosen_events(read, ws) == 2
    assert read(ws, chosen_sources) == {}

    # The ETF tab carries the same offers on the fund's row.
    tab = read(ws, prices_overview.etf_today, TODAY)
    (position,) = [p for a in tab.accounts for p in a.positions if p.asset_id == fund]
    assert position.price_source is None and position.price_sources[0].key == "xtrackers"


def test_only_a_fund_takes_a_source_and_only_a_known_one(run, fresh_workspaces):
    ws, _ = fresh_workspaces
    ids = _unlisted_funds(run, ws)
    coin = run(ws, lambda ctx: asset_for_symbol(ctx, "BTC"), now=FIRST)
    with pytest.raises(RuleError) as raised:
        _choose(run, ws, coin, "ls_tc")
    assert raised.value.code == ASSET_NOT_FUND
    with pytest.raises(RuleError) as raised:
        _choose(run, ws, ids[OTHER_ISIN], "vanguard")
    assert raised.value.code == ASSET_PRICE_SOURCE_UNKNOWN


def test_the_fetch_asks_only_the_chosen_issuer(run, read, app_engine, fresh_workspaces):
    """The SPDR-named fund chosen for iShares: SPDR's catalogue is never asked for it, and
    iShares' catalogue, which does not list it, makes it a failed fetch naming iShares."""
    ws, _ = fresh_workspaces
    ids = _unlisted_funds(run, ws)
    _choose(run, ws, ids[SPDR_ISIN], "ishares")
    fetched = Recorded()
    _, out = run_workspace(app_engine, ws, ACTOR, Sources(fetch=fetched, coingecko=None), NOW)
    assert fetched.asked("fundfinder") == 0
    assert fetched.asked("product-screener") == 1  # once, for both iShares lookups
    assert ids[SPDR_ISIN] in out.failed
    assert any(n.asset_id == ids[SPDR_ISIN] and n.issuer == "ishares" for n in out.notes)
    priced = {r.asset_id for r in _nav_rows(read, ws)}
    assert priced == {ids[ISHARES_ISIN]}  # the iShares fund itself, as before


def test_a_chosen_exchange_is_asked_daily_whatever_the_name(
    run, read, app_engine, fresh_workspaces
):
    """The iShares-named fund chosen for Lang & Schwarz: no catalogue asked for it, the
    exchange searched; a search that fails is a failed fetch of the exchange (D174's card)."""
    ws, _ = fresh_workspaces
    ids = _unlisted_funds(run, ws)
    _choose(run, ws, ids[ISHARES_ISIN], "ls_tc")
    fetched = Recorded()
    _, out = run_workspace(app_engine, ws, ACTOR, Sources(fetch=fetched, coingecko=None), NOW)
    assert fetched.asked("product-screener") == 0
    assert fetched.asked("ls-tc.de/_rpc/json/.lstc/instrument/search") == 1
    assert out.failed_sources.get(ids[ISHARES_ISIN]) == PriceSourceKind.EXCHANGE_CLOSE
    assert ids[SPDR_ISIN] not in out.failed  # the others as before


def test_seven_runs_of_a_chosen_issuer_that_does_not_know_the_fund_raise_its_card(
    run, read, app_engine, fresh_workspaces
):
    """The Xtrackers-named fund chosen for iShares, whose catalogue does not list it: a failed
    fetch each run, so D174's card names iShares after seven runs, never before."""
    ws, _ = fresh_workspaces
    ids = _unlisted_funds(run, ws)
    fund = ids[OTHER_ISIN]
    _choose(run, ws, fund, "ishares")
    now = NOW
    for n in range(7):
        now = NOW + timedelta(days=n)
        run_workspace(app_engine, ws, ACTOR, Sources(fetch=Recorded(), coingecko=None), now)
        if n == 0:
            first = {c.asset_id: c for c in _cards(read, ws, now)}
            assert (
                first.get(fund) is None or first[fund].kind is not InboxItemKind.PRICE_SOURCE_FAILED
            )
    card = {c.asset_id: c for c in _cards(read, ws, now)}[fund]
    assert card.kind is InboxItemKind.PRICE_SOURCE_FAILED
    assert "nicht von iShares" in card.reasoning
