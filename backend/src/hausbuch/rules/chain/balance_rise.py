"""A balance-only address's rise paired with an exchange withdrawal that names no network and
no hash (docs/phases/phase-7.md D180/D181 amended (e) (2), 4 Dec 2026).

Kraken's ledgers and BISON's export name neither the network nor the transaction hash of a
coin withdrawal, and a balance-only chain (BNB Smart Chain, HyperEVM, D181 (c)) reads no
history, so the only trace of the deposit is the address's native balance rising. Pure:

- `candidate`: a withdrawal in the chain's native coin naming no network and no hash (a row
  naming a network names a hash and is looked up by it, D181 (c) amended 16 Nov 2026).
- `base_units`: quantity less the exchange's fee in the coin's base units, None when that is
  not a whole number of them or not above 0.
- `pair_rises`: per own address, the surplus (the newest reading less the ledger, Σ the
  address's live movements of the coin) against each candidate's units within one smallest
  unit (D184 (1)(a)); the window judged on the stored readings: the latest reading before the
  newest that did not hold the coins (its balance at most the newest less the units, plus the
  dust) and the reading after it, which did; the candidate fits when it was sent no later
  than that reading finished and the reading without the coins started less than 48 hours
  (D184 (1)'s chain window) after it was sent. An address none of whose earlier readings
  lacked the coins pairs nothing. A withdrawal is paired with an address only when each is
  the other's one fit and every other own address on the chain has been read since the
  withdrawal was sent (one not read since may have received it too: the wallets of one
  workspace are synced one after the other, each followed by the relink); anything else
  stays open for a person (never a guess).

Fixture tests/fixtures/phase7/balance_rise.yaml.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from hausbuch.rules.chain.registry import registry
from hausbuch.schemas.chain import Chain

WINDOW = timedelta(hours=48)  # D184 (1): the chain window, measured from the withdrawal
DUST = 1  # one smallest unit of the chain's coin, D184 (1)(a)


@dataclass(frozen=True, slots=True)
class Reading:
    """One stored balance reading (a succeeded wallet_sync row with balances)."""

    started_at: datetime
    finished_at: datetime
    units: int  # the native balance in base units


@dataclass(frozen=True, slots=True)
class RiseAddress:
    ref: str
    ledger: int  # Σ the address's live movements of the native coin, base units
    readings: tuple[Reading, ...]  # oldest first, the last the newest


@dataclass(frozen=True, slots=True)
class RiseWithdrawal:
    ref: str
    units: int  # quantity − fee_quantity in base units, above 0
    at: datetime


def candidate(chain: Chain, symbol: str | None, network: str | None, tx_hash: str | None) -> bool:
    """A withdrawal the rise may pair: the chain's native coin, no network, no hash."""
    return symbol == registry().chain(chain).native_symbol and network is None and not tx_hash


def base_units(quantity: Decimal, fee: Decimal | None, decimals: int) -> int | None:
    """What arrived (the quantity that left the exchange less its fee) in base units, or None
    when it is not a whole number of them or not above 0."""
    exact = (abs(quantity) - (fee or Decimal(0))).scaleb(decimals)
    if exact <= 0 or exact != exact.to_integral_value():
        return None
    return int(exact)


def _fits(address: RiseAddress, withdrawal: RiseWithdrawal) -> bool:
    if not address.readings:
        return False
    newest = address.readings[-1]
    surplus = newest.units - address.ledger
    if surplus <= 0 or abs(withdrawal.units - surplus) > DUST:
        return False
    earlier = address.readings[:-1]
    without = [
        i for i, r in enumerate(earlier) if r.units <= newest.units - withdrawal.units + DUST
    ]
    if not without:
        return False  # every reading held the coins: nothing says when they came
    i = without[-1]
    held = address.readings[i + 1]
    return (
        withdrawal.at <= held.finished_at
        and address.readings[i].started_at < withdrawal.at + WINDOW
    )


def pair_rises(
    addresses: Sequence[RiseAddress], withdrawals: Sequence[RiseWithdrawal]
) -> dict[str, str]:
    """withdrawal ref → address ref for each pair that is each other's one fit, while every
    address has been read since the withdrawal was sent."""
    fits = {a.ref: [w.ref for w in withdrawals if _fits(a, w)] for a in addresses}
    out: dict[str, str] = {}
    for w in withdrawals:
        if any(not a.readings or a.readings[-1].finished_at < w.at for a in addresses):
            continue  # an address not read since may hold it too: its next run decides
        where = [a for a, refs in fits.items() if w.ref in refs]
        if len(where) == 1 and fits[where[0]] == [w.ref]:
            out[w.ref] = where[0]
    return out


__all__ = [
    "DUST",
    "WINDOW",
    "Reading",
    "RiseAddress",
    "RiseWithdrawal",
    "base_units",
    "candidate",
    "pair_rises",
]
