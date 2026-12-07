"""rules/fund_sources against tests/fixtures/phase10/fund_price_sources.yaml (phase 10 §7.28 (a),
D383)."""

import fixture_models_phase10 as phase10
import pytest

from hausbuch.rules.fund_sources import EXCHANGE, FundFacts, offers
from hausbuch.services.prices import lang_schwarz

FIXTURE = phase10.load("fund_price_sources")


@pytest.mark.parametrize("case", FIXTURE.cases, ids=[c.id for c in FIXTURE.cases])
def test_fixture(case):
    f = case.fund
    got = offers(
        FundFacts(
            isin=f.isin,
            chosen=f.chosen,
            registry_issuer=f.registry_issuer,
            stored_issuer=f.stored_issuer,
            exchange_stored=f.exchange_stored,
            branded=f.branded,
        ),
        FIXTURE.issuers,
    )
    assert got.proposed == case.expect.proposed
    assert list(got.keys) == case.expect.offers


def test_exchange_key_is_the_venue():
    assert EXCHANGE == lang_schwarz.VENUE


def test_every_source_key_fits_the_patch_pattern():
    """PATCH /assets/{id} takes `price_source` by the pattern ^[a-z_]{1,20}$: every issuer
    adapter's key and the exchange's must fit it, or that source could never be chosen."""
    import re

    from hausbuch.services.prices import lang_schwarz
    from hausbuch.services.prices.issuer_nav import ADAPTERS

    for key in [*ADAPTERS, lang_schwarz.VENUE]:
        assert re.fullmatch(r"[a-z_]{1,20}", key), key
