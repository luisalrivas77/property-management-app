"""Deutsche Bundesbank MFI mortgage-rate CSV parser and verified fallback loader.

Pure rules (no network or DB I/O). Sits outside `rules/health/` and `rules/plan/` so
`services.health.rule_version()` stays unchanged.
"""

import csv
import io
import re
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from functools import lru_cache
from pathlib import Path

import yaml

_PERIOD_RE = re.compile(r"^[0-9]{4}-(0[1-9]|1[0-2])$")
_RATE_PLACES = Decimal("0.000001")
_HUNDRED = Decimal("100")
_ZERO = Decimal("0")
_ONE = Decimal("1")
_MISSING_MARKERS = frozenset({"", ".", "-", "...", "…"})

_FALLBACK_PATH = Path(__file__).resolve().parent / "property_costs" / "mortgage_rates_fallback.yaml"


@dataclass(frozen=True)
class BundesbankSeriesSpec:
    series_key: str
    bundesbank_key: str
    url: str


BUNDESBANK_SERIES: dict[str, BundesbankSeriesSpec] = {
    "1_5y": BundesbankSeriesSpec(
        series_key="1_5y",
        bundesbank_key="BBIM1.M.DE.B.A2C.I.R.A.2250.EUR.N",
        url="https://api.statistiken.bundesbank.de/rest/data/BBIM1/M.DE.B.A2C.I.R.A.2250.EUR.N?startPeriod=2023-01&format=csv&lang=de",
    ),
    "5_10y": BundesbankSeriesSpec(
        series_key="5_10y",
        bundesbank_key="BBIM1.M.DE.B.A2C.O.R.A.2250.EUR.N",
        url="https://api.statistiken.bundesbank.de/rest/data/BBIM1/M.DE.B.A2C.O.R.A.2250.EUR.N?startPeriod=2023-01&format=csv&lang=de",
    ),
    "over_10y": BundesbankSeriesSpec(
        series_key="over_10y",
        bundesbank_key="BBIM1.M.DE.B.A2C.P.R.A.2250.EUR.N",
        url="https://api.statistiken.bundesbank.de/rest/data/BBIM1/M.DE.B.A2C.P.R.A.2250.EUR.N?startPeriod=2023-01&format=csv&lang=de",
    ),
}

SERIES_ORDER: tuple[str, ...] = ("1_5y", "5_10y", "over_10y")


@dataclass(frozen=True)
class ParsedRatePoint:
    period: str
    rate: Decimal
    provisional: bool


@dataclass(frozen=True)
class ParsedBundesbankSeries:
    series_key: str
    bundesbank_key: str
    source_updated_at: str | None
    points: tuple[ParsedRatePoint, ...]


@dataclass(frozen=True)
class FallbackRatesBundle:
    source: str
    as_of: str
    source_updated_at: str | None
    series: dict[str, ParsedBundesbankSeries]


def _parse_german_percent(raw: str) -> Decimal:
    normalized = raw.strip().replace(",", ".")
    try:
        pct = Decimal(normalized)
    except InvalidOperation as exc:
        raise ValueError(f"invalid percentage value: {raw!r}") from exc
    if not pct.is_finite():
        raise ValueError(f"non-finite percentage value: {raw!r}")
    rate = (pct / _HUNDRED).quantize(_RATE_PLACES, rounding=ROUND_HALF_UP)
    if not (_ZERO <= rate < _ONE):
        raise ValueError(f"mortgage rate out of range [0, 1): {rate}")
    return rate


def parse_bundesbank_csv(csv_text: str, series_key: str) -> ParsedBundesbankSeries:
    """Parse a Deutsche Bundesbank semicolon-separated CSV (`YYYY-MM;4,03;Vorläufiger Wert`).

    Strips UTF-8 BOM, extracts `Stand vom;...` metadata, skips blank/header/`.`, converts German
    comma percentages to decimal rates (6 decimal places), and marks provisional rows when
    `'vorläufig'` appears in the status flag column.
    """
    spec = BUNDESBANK_SERIES.get(series_key)
    if spec is None:
        raise ValueError(f"unknown mortgage rate series: {series_key}")
    if "\x00" in csv_text:
        raise ValueError("malformed mortgage rate CSV")

    cleaned = csv_text.lstrip("\ufeff")
    reader = csv.reader(io.StringIO(cleaned), delimiter=";")
    source_updated_at: str | None = None
    by_period: dict[str, ParsedRatePoint] = {}

    try:
        for row in reader:
            if not row or all(not cell.strip() for cell in row):
                continue
            first = row[0].strip()
            if first.lower() == "stand vom":
                if len(row) >= 2 and row[1].strip():
                    source_updated_at = row[1].strip()
                continue
            if not _PERIOD_RE.fullmatch(first):
                continue
            if len(row) < 2:
                continue
            value_cell = row[1].strip()
            if value_cell in _MISSING_MARKERS:
                continue
            rate = _parse_german_percent(value_cell)
            flag = row[2].strip() if len(row) >= 3 else ""
            provisional = "vorläufig" in flag.lower()
            by_period[first] = ParsedRatePoint(period=first, rate=rate, provisional=provisional)
    except csv.Error as exc:
        raise ValueError("malformed mortgage rate CSV") from exc

    if not by_period:
        raise ValueError(f"no mortgage rate observations found for series {series_key}")

    points = tuple(by_period[p] for p in sorted(by_period))
    return ParsedBundesbankSeries(
        series_key=spec.series_key,
        bundesbank_key=spec.bundesbank_key,
        source_updated_at=source_updated_at,
        points=points,
    )


@lru_cache(maxsize=1)
def load_fallback_rates() -> FallbackRatesBundle:
    """Load the verified 24-month official Bundesbank fallback rates from YAML."""
    data = yaml.safe_load(_FALLBACK_PATH.read_text(encoding="utf-8"))
    source_updated_at = data.get("source_updated_at")
    series: dict[str, ParsedBundesbankSeries] = {}
    for key in SERIES_ORDER:
        entry = data["series"][key]
        points = tuple(
            ParsedRatePoint(
                period=str(p["period"]),
                rate=Decimal(str(p["rate"])).quantize(_RATE_PLACES, rounding=ROUND_HALF_UP),
                provisional=bool(p.get("provisional", False)),
            )
            for p in sorted(entry["points"], key=lambda item: str(item["period"]))
        )
        series[key] = ParsedBundesbankSeries(
            series_key=key,
            bundesbank_key=str(entry["bundesbank_key"]),
            source_updated_at=source_updated_at,
            points=points,
        )
    return FallbackRatesBundle(
        source=str(data["source"]),
        as_of=str(data["as_of"]),
        source_updated_at=source_updated_at,
        series=series,
    )
