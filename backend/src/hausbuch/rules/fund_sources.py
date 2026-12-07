"""The price sources a fund is offered on „Kursquelle wählen“ (docs/phases/phase-10.md §7.28 (a),
D383; fixture tests/fixtures/phase10/fund_price_sources.yaml). Pure: the caller passes the
adapters' order, the facts it read and the issuers whose brand the fund's name names.

A fund without an ISIN is offered nothing: every source is asked by ISIN. Otherwise every issuer
and the exchange (`EXCHANGE`, Lang & Schwarz). The proposal is the first of: the household's
choice; the registry's issuer; the issuer of the stored NAV reference; the exchange when one of
its prices is stored; the first issuer whose brand the name names; the exchange when the name
names none. The offers: the proposal first, then the issuers in order, the exchange last.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

EXCHANGE = "ls_tc"  # services.prices.lang_schwarz.VENUE


@dataclass(frozen=True)
class FundFacts:
    isin: str | None
    chosen: str | None = None
    registry_issuer: str | None = None
    stored_issuer: str | None = None
    exchange_stored: bool = False
    branded: Sequence[str] = field(default_factory=tuple)  # the issuers the name names


@dataclass(frozen=True)
class Offers:
    proposed: str | None
    keys: tuple[str, ...]


def offers(fund: FundFacts, issuers: Sequence[str]) -> Offers:
    if not fund.isin:
        return Offers(proposed=None, keys=())
    branded = [i for i in issuers if i in set(fund.branded)]
    candidates = [
        fund.chosen,
        fund.registry_issuer,
        fund.stored_issuer,
        EXCHANGE if fund.exchange_stored else None,
        branded[0] if branded else EXCHANGE,
    ]
    every = [*issuers, EXCHANGE]
    proposed = next(c for c in candidates if c is not None and c in every)
    return Offers(proposed=proposed, keys=(proposed, *(k for k in every if k != proposed)))
