"""Kraken's ledgers export (docs/phases/phase-6.md D178 amended (5), 4 Dec 2026; fixture
tests/fixtures/phase6/kraken_csv.yaml).

Comma-separated, every cell quoted, one row per ledger entry, oldest first (read on Luis's
export of 2 Dec 2026 on his computer, never committed): txid (the ledger id), refid (the
trade's id, shared by its two rows, or a funding reference), time (YYYY-MM-DD HH:MM:SS in UTC,
as Kraken's own statement of the same rows says; a fraction of a second is accepted), type,
subtype, aclass, subclass, asset, wallet, amount (signed, before the fee), fee (unsigned),
balance, the three USD figures and feecurrency (empty when there is no fee). The columns are
read by name; txid, refid, time, type, asset, amount, fee, feecurrency, balance and wallet are
read (balance, wallet and feecurrency are optional). An export without feecurrency (Kraken's
older layout) pays every fee in the row's asset.

Kraken's older asset codes (XXBT, XBT, ZEUR, XETH, XXDG, XDG) are read as BTC, EUR, ETH and
DOGE. Amounts are parsed into Decimal from the text, never through float; an error message
names the row number, never a cell.
"""

import csv
import io
import re
from datetime import UTC, datetime
from decimal import Decimal

from pydantic import ValidationError

from hausbuch.rules import errors as E
from hausbuch.rules.errors import RuleError
from hausbuch.schemas.household import KrakenRow

from . import KRAKEN_COLUMNS, ExportKind, read_export

_SIGNED = re.compile(r"^-?[0-9]+(\.[0-9]+)?$")
_UNSIGNED = re.compile(r"^[0-9]+(\.[0-9]+)?$")
_MAX_INT_DIGITS = 20  # numeric(38,18) -> 38 - 18
_MAX_FRAC_DIGITS = 18
_DATE = "%Y-%m-%d %H:%M:%S"
# Kraken's legacy asset codes, still written by older exports.
_LEGACY = {"XXBT": "BTC", "XBT": "BTC", "ZEUR": "EUR", "XETH": "ETH", "XXDG": "DOGE", "XDG": "DOGE"}


def _decimal(cell: str, pattern: re.Pattern[str], n: int) -> Decimal:
    cell = cell.strip()
    if not pattern.match(cell):
        raise RuleError(E.EXCHANGE_UNREADABLE, f"row {n}: an amount is not readable")
    return Decimal(cell)


def _optional_balance(cell: str) -> Decimal | None:
    """Parse Kraken's optional `balance` cell leniently: empty, malformed, scientific notation,
    or values outside `numeric(38,18)` (> 20 integer or > 18 fractional significant digits)
    yield None so valid movements still import and fall back to manual balance review."""
    text = cell.strip()
    if not text or not _SIGNED.match(text):
        return None
    int_part, _, frac_part = text.lstrip("-").partition(".")
    int_trimmed = int_part.lstrip("0")
    frac_trimmed = frac_part.rstrip("0")
    if len(int_trimmed) > _MAX_INT_DIGITS or len(frac_trimmed) > _MAX_FRAC_DIGITS:
        return None
    if not int_trimmed and not frac_trimmed:
        return Decimal(0)
    return Decimal(text)


def _time(cell: str, n: int) -> datetime:
    text = cell.strip()
    try:
        if "." in text:
            return datetime.strptime(text, _DATE + ".%f").replace(tzinfo=UTC)
        return datetime.strptime(text, _DATE).replace(tzinfo=UTC)
    except ValueError:
        raise RuleError(E.EXCHANGE_UNREADABLE, f"row {n}: the time is not readable") from None


def _asset(cell: str) -> str:
    code = cell.strip().upper()
    return _LEGACY.get(code, code)


def parse_text(text: str) -> list[KrakenRow]:
    try:
        rows = [r for r in csv.reader(io.StringIO(text.lstrip("﻿"))) if any(r)]
    except csv.Error:
        raise RuleError(E.EXCHANGE_UNREADABLE, "the CSV is malformed") from None
    if not rows:
        raise RuleError(E.EXCHANGE_UNREADABLE, "not Kraken's ledgers export")
    header = [cell.strip() for cell in rows[0]]
    if not set(header) >= KRAKEN_COLUMNS:
        raise RuleError(E.EXCHANGE_UNREADABLE, "not Kraken's ledgers export")
    col = {
        name: header.index(name)
        for name in (*KRAKEN_COLUMNS, "feecurrency", "balance", "wallet")
        if name in header
    }
    out = []
    for n, row in enumerate(rows[1:], start=1):
        if len(row) != len(header):
            raise RuleError(E.EXCHANGE_UNREADABLE, f"row {n}: {len(row)} cells")
        asset = _asset(row[col["asset"]])
        fee_cell = row[col["feecurrency"]].strip() if "feecurrency" in col else ""
        balance_cell = row[col["balance"]].strip() if "balance" in col else ""
        wallet_cell = row[col["wallet"]].strip() if "wallet" in col else ""
        try:
            out.append(
                KrakenRow(
                    occurred_at=_time(row[col["time"]], n),
                    txid=row[col["txid"]].strip(),
                    refid=row[col["refid"]].strip(),
                    type=row[col["type"]].strip(),
                    asset=asset,
                    amount=_decimal(row[col["amount"]], _SIGNED, n),
                    fee=_decimal(row[col["fee"]], _UNSIGNED, n),
                    fee_asset=_asset(fee_cell) if fee_cell else asset,
                    balance=_optional_balance(balance_cell) if balance_cell else None,
                    wallet=wallet_cell or None,
                )
            )
        except ValidationError:
            raise RuleError(E.EXCHANGE_UNREADABLE, f"row {n}: a value is out of range") from None
    return out


def parse(data: bytes) -> list[KrakenRow]:
    """The upload's bytes (the CSV, or a ZIP with it) to Kraken's ledger rows."""
    export = read_export(data)
    if export.kind is not ExportKind.KRAKEN:
        raise RuleError(E.EXCHANGE_UNREADABLE, "not Kraken's ledgers export")
    return parse_text(export.text)
