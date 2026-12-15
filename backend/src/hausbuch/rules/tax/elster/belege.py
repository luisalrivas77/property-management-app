"""The Belegabruf read by code (docs/phases/phase-12.md §11, D698; fixture elster_belege.yaml).
Pure, no model, no database.

**Reading** (`parse`): one decrypted certificate (the XML ELSTER's `Datenpaket` holds after
EricDekodiereDaten) into the fields the app keeps, by ELSTER's field assignment
(Zuordnungsinformationen ESt_2026 of 45.2.6.0, the schemas of VaSt 2023 to 2026):

- VaSt_LStB → the fields of a read Lohnsteuerbescheinigung (`WageCertificate`, phase 4b §5.1):
  BruttoArbLohn → gross (Nr. 3), LSteuer → income_tax (4), Soli (5), ArbnKiSteuer (6),
  EhegKiSteuer (7), LeistungenProgVorbeh (15), KurzArbGeld (15a), StFreiArbgLeistg (17),
  PauschArbgLeistg (18), ArbgAnteilRenVers (22a), ArbnAnteilRenVers (23a), ArbnAnteilBerufsVers
  (23b), StFreiGeKrankVers (24a), StFreiPrKrankVers (24b), StFreiGePflegVers (24c),
  ArbnAnteilKrankVers (25), ArbnAnteilPflegVers (26), ArbnAnteilArblVers (27); the class of the
  latest ELStAM entry, a Faktor beside it, a church tax mark. The period is `Zeitraum/Von,Bis`
  since 202601 and `Dauer/Anfang,Ende` (TTMM) with `Jahr` before. An amount the certificate
  does not list is 0. ArbgAnteilBerufsVers (22b) has no field in the app and is not read.
- VaSt_LErsL → each `Leistung` with ELSTER's label (`Art`, free text) mapped to the app's
  benefit kind by its words, `other` otherwise.
- VaSt_KRV → each contribution line (kind code and amount); VaSt_RIE, VaSt_RUE → the provider
  and the contributions; VaSt_Pers1, VaSt_Pers2 → the identity's fields.
- Anything else (another type, an unknown schema version, XML that does not read) is
  `unparsed`: stored and listed, never compared.

**Comparing** (`compare`), per §11: a wage certificate with the app's rows of the same owner,
matched by period and employer (the same period and employer first, then the same period, then
the same employer over an overlapping period), each row matched once:
`confirmed` (equal to the cent in every field both sides state), `differs` (the fields and
both values), `proposed` (no row), `missing_at_elster` (a row and no certificate, only for an
owner with a completed fetch). A benefit kind's sum per owner against the typed
`replacement_income` rows of that kind (and the bookings' sum shown beside it), the same four
cases. Insurance and pension certificates are `shown`; master data are `identity_proposed`
with the fields the identity lacks or holds otherwise (`confirmed` when none). The app's rows
are never changed here: a take-over writes a new row in the service.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from decimal import Decimal, InvalidOperation

from pydantic import SecretStr, ValidationError

from hausbuch.schemas.elster_belege import (
    HOUSEHOLD_MASTER_FIELDS,
    OWNER_MASTER_FIELDS,
    AppWageRow,
    BelegCompareInputs,
    BelegDifference,
    BelegItem,
    BenefitFields,
    FetchedBeleg,
    InsuranceAmount,
    MasterFields,
    ParsedBeleg,
    PensionFields,
    WageFields,
)
from hausbuch.schemas.employment import CERTIFICATE_AMOUNTS, employer_key

CENT = Decimal("0.01")

# VaSt_LStB element → WageCertificate field (the module docstring).
LSTB_AMOUNTS: dict[str, str] = {
    "BruttoArbLohn": "gross",
    "LSteuer": "income_tax",
    "Soli": "soli",
    "ArbnKiSteuer": "church_tax",
    "EhegKiSteuer": "church_tax_spouse",
    "LeistungenProgVorbeh": "replacement_benefits",
    "KurzArbGeld": "short_time_allowance",
    "StFreiArbgLeistg": "employer_commute_tax_free",
    "PauschArbgLeistg": "employer_commute_flat_taxed",
    "ArbgAnteilRenVers": "pension_employer",
    "ArbnAnteilRenVers": "pension_employee",
    "ArbnAnteilBerufsVers": "pension_employee_professional",
    "StFreiGeKrankVers": "subsidy_health",
    "StFreiPrKrankVers": "subsidy_private_health",
    "StFreiGePflegVers": "subsidy_care",
    "ArbnAnteilKrankVers": "health_employee",
    "ArbnAnteilPflegVers": "care_employee",
    "ArbnAnteilArblVers": "unemployment_employee",
}
assert sorted(LSTB_AMOUNTS.values()) == sorted(CERTIFICATE_AMOUNTS)

# The wage fields compared, in the order a difference lists them.
WAGE_COMPARED = ("tax_class", *CERTIFICATE_AMOUNTS)

# ELSTER's religion letters (VaSt_Pers2, Kirchensteuerabzug) → the ESt 1 A code
# (Religionsschluessel_ab_VZ_2014). „lt“ (evangelisch-lutherisch) has no code of its own on
# the form and is „02 Evangelisch“; a letter not listed proposes nothing.
RELIGION_CODES: dict[str, str] = {
    "--": "11",
    "ev": "02",
    "lt": "02",
    "rk": "03",
    "ak": "04",
    "rf": "05",
    "fr": "07",
    "iw": "12",
    "fb": "13",
    "fg": "14",
    "fm": "15",
    "fa": "16",
    "fs": "17",
    "ishe": "18",
    "il": "19",
    "jh": "24",
    "ib": "25",
    "isby": "26",
    "isrp": "27",
    "issl": "28",
    "isnw": "29",
}

# ELSTER's benefit label (LErsL `Art`) → the app's kind, by a word it contains.
BENEFIT_WORDS: tuple[tuple[str, str], ...] = (
    ("elterngeld", "elterngeld"),
    ("mutterschaftsgeld", "mutterschaftsgeld"),
    ("kurzarbeitergeld", "kurzarbeitergeld"),
    ("krankengeld", "krankengeld"),
    ("arbeitslosengeld", "arbeitslosengeld"),
)

# The schema versions the parser reads per type (root attribute `version`); another version
# is unparsed rather than guessed.
KNOWN_VERSIONS: dict[str, frozenset[str]] = {
    "VaSt_LStB": frozenset({"202301", "202401", "202501", "202601"}),
    "VaSt_LErsL": frozenset({"202301", "202401", "202501", "202601"}),
    "VaSt_KRV": frozenset({"202301", "202401", "202501", "202601"}),
    "VaSt_RIE": frozenset({"202301", "202401", "202501", "202601"}),
    "VaSt_RUE": frozenset({"202301", "202401", "202501", "202601"}),
    "VaSt_Pers1": frozenset({"4"}),
    "VaSt_Pers2": frozenset({"1"}),
}


# --- Reading ---------------------------------------------------------------------------------


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(node: ET.Element | None, name: str) -> ET.Element | None:
    if node is None:
        return None
    return next((c for c in node if _local(c.tag) == name), None)


def _children(node: ET.Element | None, name: str) -> list[ET.Element]:
    return [] if node is None else [c for c in node if _local(c.tag) == name]


def _path(node: ET.Element | None, path: str) -> ET.Element | None:
    for name in path.split("/"):
        node = _child(node, name)
    return node


def _text(node: ET.Element | None, path: str | None = None) -> str | None:
    if path is not None:
        node = _path(node, path)
    if node is None:
        return None
    return (node.text or "").strip() or None


def _money(value: str | None) -> Decimal | None:
    if value is None:
        return None
    try:
        amount = Decimal(value)
    except InvalidOperation:
        return None
    if not amount.is_finite() or abs(amount) >= Decimal("1e12"):
        return None
    return amount.quantize(CENT)


def _date(value: str | None, fmt: str) -> date | None:
    """A date in one of ELSTER's formats: TT.MM.JJJJ (`dmy`) or JJJJMMTT (`ymd`)."""
    if value is None:
        return None
    try:
        if fmt == "dmy" and re.fullmatch(r"[0-9]{2}\.[0-9]{2}\.[0-9]{4}", value):
            return date(int(value[6:]), int(value[3:5]), int(value[:2]))
        if fmt == "ymd" and re.fullmatch(r"[0-9]{8}", value):
            return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        return None
    return None


def _ttmm(value: str | None, year: int | None) -> date | None:
    if value is None or year is None or not re.fullmatch(r"[0-9]{4}", value):
        return None
    try:
        return date(year, int(value[2:]), int(value[:2]))
    except ValueError:
        return None


def _year(value: str | None) -> int | None:
    return int(value) if value is not None and re.fullmatch(r"[0-9]{4}", value) else None


def _short(value: str | None, limit: int) -> str | None:
    return None if value is None else value[:limit]


def _idnr(value: str | None) -> SecretStr | None:
    return SecretStr(value) if value is not None and re.fullmatch(r"[0-9]{11}", value) else None


def _unparsed(beleg_type: str, version: str | None) -> ParsedBeleg:
    kind_type = beleg_type if re.fullmatch(r"VaSt_[A-Za-z0-9]{1,12}", beleg_type) else "VaSt_XYZ"
    return ParsedBeleg(type=kind_type, schema_version=version, kind="unparsed")


def _wage(root: ET.Element, version: str) -> ParsedBeleg:
    reasons = _child(root, "Besteuerungsgrund")
    amounts = {
        field: _money(_text(reasons, element)) or Decimal("0.00")
        for element, field in LSTB_AMOUNTS.items()
    }
    # The ELStAM in force last (by GueltigAb, TTMM; the document's order breaks a tie).
    elstam = _children(_child(root, "Besteuerungsmerkmal"), "ELStAM")
    current = None
    if elstam:
        current = max(
            enumerate(elstam),
            key=lambda e: (
                (_text(e[1], "GueltigAb") or "0000")[2:] + (_text(e[1], "GueltigAb") or "0000")[:2],
                e[0],
            ),
        )[1]
    klasse = _text(current, "Steuerklasse/Klasse")
    tax_class = int(klasse) if klasse in ("1", "2", "3", "4", "5", "6") else None
    factor = _text(current, "Steuerklasse/Faktor") is not None if current is not None else None
    church = None
    if current is not None:
        mark = _text(current, "Kirchensteuerabzug/Konfession")
        church = mark is not None and mark != "--"
    if version >= "202601":
        period_from = _date(_text(root, "Zeitraum/Von"), "dmy")
        period_to = _date(_text(root, "Zeitraum/Bis"), "dmy")
    else:
        year = _year(_text(root, "Dauer/Jahr"))
        period_from = _ttmm(_text(root, "Dauer/Anfang"), year)
        period_to = _ttmm(_text(root, "Dauer/Ende"), year)
    wage = WageFields(
        employer=_short(_text(root, "ArbGName"), 120),
        period_from=period_from,
        period_to=period_to,
        tax_class=tax_class,
        tax_class_factor=factor,
        church_tax_marked=church,
        **amounts,
    )
    return ParsedBeleg(
        type="VaSt_LStB",
        schema_version=version,
        kind="wage",
        idnr=_idnr(_text(root, "Allgemein/IdNr")),
        tax_year=period_from.year if period_from else None,
        wage=wage,
    )


def benefit_kind(label: str | None) -> str:
    """The app's benefit kind for ELSTER's label (`Art`), `other` when it names none."""
    folded = (label or "").casefold()
    return next((kind for word, kind in BENEFIT_WORDS if word in folded), "other")


def _benefits(root: ET.Element, version: str) -> ParsedBeleg:
    out = []
    for leistung in _children(root, "Leistung"):
        amount = _money(_text(leistung, "Betrag"))
        if amount is None:
            continue
        label = _text(leistung, "Art")
        spans = [
            z
            for payer in _children(leistung, "LeistungsPflichtiger")
            for z in _children(payer, "Zeitraum")
        ]
        starts = [d for z in spans if (d := _date(_text(z, "Beginn"), "ymd"))]
        ends = [d for z in spans if (d := _date(_text(z, "Ende"), "ymd"))]
        out.append(
            BenefitFields(
                benefit=benefit_kind(label),
                label=_short(label, 120),
                amount=amount,
                period_from=min(starts) if starts else None,
                period_to=max(ends) if ends else None,
            )
        )
    return ParsedBeleg(
        type="VaSt_LErsL",
        schema_version=version,
        kind="benefit",
        idnr=_idnr(_text(root, "LeistungsEmpfaenger/IdNr")),
        tax_year=_year(_text(root, "Zuflussjahr")),
        benefits=out,
    )


def _insurance(root: ET.Element, version: str) -> ParsedBeleg:
    case = _child(root, "BetroffenerFall")
    person = _path(case, "BetroffenePerson")
    holder = _text(person, "WeiterePerson/NatPerson/IdNr")  # the policyholder, when another
    lines = []
    for contract in _children(root, "Vertragsdaten"):
        for row in _children(contract, "Beitragsdaten"):
            code, amount = _text(row, "BetragArt"), _money(_text(row, "Betrag"))
            if code is not None and re.fullmatch(r"[0-9]{2}", code) and amount is not None:
                lines.append(InsuranceAmount(code=code, amount=amount))
    return ParsedBeleg(
        type="VaSt_KRV",
        schema_version=version,
        kind="insurance",
        idnr=_idnr(holder or _text(person, "NatPerson/IdNr")),
        tax_year=_year(_text(case, "Meldejahr")),
        insurance=lines,
    )


def _pension(root: ET.Element, beleg_type: str, version: str) -> ParsedBeleg:
    case = _child(root, "BetroffenerFall")
    total = Decimal("0.00")
    contracts = _children(root, "Vertragsdaten")
    intended = any(_text(c, "SteuerlBerueckAV") != "Nein" for c in contracts) if contracts else True
    for contract in contracts:
        rows = _children(contract, "BeitragsDaten") + [
            w for b in _children(contract, "Beitragsdaten") for w in _children(b, "Werte")
        ]
        for row in rows:
            total += _money(_text(row, "Betrag")) or Decimal("0.00")
    return ParsedBeleg(
        type=beleg_type,
        schema_version=version,
        kind="riester" if beleg_type == "VaSt_RIE" else "ruerup",
        idnr=_idnr(_text(case, "NatPerson/IdNr")),
        tax_year=_year(_text(case, "Meldejahr")),
        pension=PensionFields(
            provider=_short(_text(root, "Versicherung/Name"), 120),
            amount=total,
            deduction_intended=intended,
        ),
    )


def _fit(value: str | None, limit: int) -> str | None:
    """Keep a master-data text only when it fits ELSTER's form cap (never silently truncate)."""
    return value if value is not None and 1 <= len(value) <= limit else None


def _postcode(value: str | None) -> str | None:
    return value if value is not None and re.fullmatch(r"[0-9]{5}", value) else None


def _master(root: ET.Element, beleg_type: str, version: str) -> ParsedBeleg:
    if beleg_type == "VaSt_Pers2":
        letter = _text(root, "Religion")
        master = MasterFields(religion=RELIGION_CODES.get(letter or ""))
        return ParsedBeleg(
            type=beleg_type,
            schema_version=version,
            kind="master",
            idnr=_idnr(_text(root, "IdNr")),
            master=master,
        )
    person = _path(root, "Inhaber/NatPers")
    address = _path(person, "AdrKette/StrAdr")
    master = MasterFields(
        last_name=_fit(_text(person, "Name"), 25),
        first_name=_fit(_text(person, "Vorname"), 25),
        title=_fit(_text(person, "Titel"), 25),
        birth_date=_date(_text(person, "GebDat"), "ymd"),
        street=_fit(_text(address, "Str"), 25),
        house_number=_fit(_text(address, "HausNr"), 4),
        house_number_suffix=_fit(_text(address, "HausNrZu"), 6),
        address_extra=_fit(_text(address, "AdressErg"), 25),
        postcode=_postcode(_text(address, "Plz")),
        city=_fit(_text(address, "Ort"), 25),
    )
    return ParsedBeleg(
        type=beleg_type,
        schema_version=version,
        kind="master",
        idnr=_idnr(_text(person, "SteuerIDs/PersIdNr")),
        master=master,
    )


def parse(beleg_type: str, xml: bytes) -> ParsedBeleg:
    """One decrypted certificate read by code (the module docstring); `unparsed` for a type,
    a version or a document the parser does not read. Never raises on the data."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError:
        return _unparsed(beleg_type, None)
    version = root.get("version")
    if _local(root.tag) != beleg_type or version not in KNOWN_VERSIONS.get(beleg_type, ()):
        return _unparsed(beleg_type, version[:16] if version else None)
    try:
        if beleg_type == "VaSt_LStB":
            return _wage(root, version)
        if beleg_type == "VaSt_LErsL":
            return _benefits(root, version)
        if beleg_type == "VaSt_KRV":
            return _insurance(root, version)
        if beleg_type in ("VaSt_RIE", "VaSt_RUE"):
            return _pension(root, beleg_type, version)
        return _master(root, beleg_type, version)
    except ValidationError:
        return _unparsed(beleg_type, version)


# --- Comparing -------------------------------------------------------------------------------


def _show(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return f"{value.quantize(CENT):f}"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def wage_differences(app: WageFields, elster: WageFields) -> list[BelegDifference]:
    """The compared fields both sides state that are not equal to the cent."""
    out = []
    for name in WAGE_COMPARED:
        a, e = getattr(app, name), getattr(elster, name)
        if a is None or e is None or a == e:
            continue
        out.append(BelegDifference(field=name, app=_show(a), elster=_show(e)))
    return out


def _negative(fields: WageFields) -> bool:
    return any((getattr(fields, n) or 0) < 0 for n in CERTIFICATE_AMOUNTS)


def _overlap(a: WageFields, b: WageFields) -> bool:
    if None in (a.period_from, a.period_to, b.period_from, b.period_to):
        return True  # a period not stated does not keep two apart
    return a.period_from <= b.period_to and b.period_from <= a.period_to


def _same_period(a: WageFields, b: WageFields) -> bool:
    return a.period_from is not None and (a.period_from, a.period_to) == (
        b.period_from,
        b.period_to,
    )


def _same_employer(a: WageFields, b: WageFields) -> bool:
    return (
        a.employer is not None
        and b.employer is not None
        and employer_key(a.employer) == employer_key(b.employer)
    )


def match_wages(
    fetched: list[FetchedBeleg], rows: list[AppWageRow]
) -> tuple[list[tuple[FetchedBeleg, AppWageRow]], list[FetchedBeleg], list[AppWageRow]]:
    """Pairs (certificate, row) of one owner, each used once, in three passes (the module
    docstring); then the certificates and rows left over."""
    pairs: list[tuple[FetchedBeleg, AppWageRow]] = []
    left_f, left_r = list(fetched), list(rows)
    tests = (
        lambda f, r: _same_period(f, r) and _same_employer(f, r),
        _same_period,
        lambda f, r: _same_employer(f, r) and _overlap(f, r),
    )
    for test in tests:
        for f in list(left_f):
            wage = f.parsed.wage
            hit = next((r for r in left_r if wage is not None and test(wage, r.fields)), None)
            if hit is not None:
                pairs.append((f, hit))
                left_f.remove(f)
                left_r.remove(hit)
    return pairs, left_f, left_r


def _wage_values(fields: WageFields) -> dict[str, str]:
    out = {}
    for name in ("employer", "period_from", "period_to", *WAGE_COMPARED):
        shown = _show(getattr(fields, name))
        if shown is not None:
            out[name] = shown
    return out


def _wage_items(inputs: BelegCompareInputs, kept: set[tuple[str, str]]) -> list[BelegItem]:
    items = []
    fetched_owners = set(inputs.fetched_owners)
    by_owner_f: dict[str, list[FetchedBeleg]] = defaultdict(list)
    by_owner_r: dict[str, list[AppWageRow]] = defaultdict(list)
    for f in inputs.fetched:
        if f.parsed.kind == "wage" and f.parsed.wage is not None:
            by_owner_f[f.owner].append(f)
    for r in inputs.wage_rows:
        by_owner_r[r.owner].append(r)
    for owner in sorted(set(by_owner_f) | set(by_owner_r)):
        pairs, only_f, only_r = match_wages(by_owner_f[owner], by_owner_r[owner])
        for f, r in pairs:
            wage = f.parsed.wage
            assert wage is not None
            diff = wage_differences(r.fields, wage)
            items.append(
                BelegItem(
                    kind="wage",
                    outcome="differs" if diff else "confirmed",
                    owner=owner,
                    fetched_ids=[f.id],
                    app_ids=[r.id],
                    label=wage.employer or r.fields.employer,
                    differences=diff,
                    kept=bool(diff) and (f.id, r.id) in kept,
                    values=_wage_values(wage),
                    negative=_negative(wage),
                )
            )
        for f in only_f:
            wage = f.parsed.wage
            assert wage is not None
            items.append(
                BelegItem(
                    kind="wage",
                    outcome="proposed",
                    owner=owner,
                    fetched_ids=[f.id],
                    label=wage.employer,
                    values=_wage_values(wage),
                    negative=_negative(wage),
                )
            )
        if owner in fetched_owners:
            for r in only_r:
                items.append(
                    BelegItem(
                        kind="wage",
                        outcome="missing_at_elster",
                        owner=owner,
                        app_ids=[r.id],
                        label=r.fields.employer,
                    )
                )
    return items


def _benefit_items(inputs: BelegCompareInputs, kept: set[tuple[str, str]]) -> list[BelegItem]:
    elster: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    sources: dict[tuple[str, str], list[str]] = defaultdict(list)
    labels: dict[tuple[str, str], list[str]] = defaultdict(list)
    for f in inputs.fetched:
        for b in f.parsed.benefits:
            key = (f.owner, b.benefit)
            elster[key] += b.amount
            if f.id not in sources[key]:
                sources[key].append(f.id)
            if b.label and b.label not in labels[key]:
                labels[key].append(b.label)
    typed: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    rows: dict[tuple[str, str], list[str]] = defaultdict(list)
    for r in inputs.benefit_rows:
        typed[(r.owner, r.benefit)] += r.amount
        rows[(r.owner, r.benefit)].append(r.id)
    booked = {(b.owner, b.benefit): b.booked for b in inputs.booked}
    fetched_owners = set(inputs.fetched_owners)
    items = []
    for key in sorted(set(elster) | set(rows)):
        owner, benefit = key
        values = {"benefit": benefit}
        if key in booked:
            values["booked"] = _show(booked[key]) or ""
        if key in elster:
            values["amount"] = _show(elster[key]) or ""
        label = ", ".join(labels.get(key, [])) or benefit
        if key in elster and key in rows:
            differs = typed[key] != elster[key]
            diff = (
                [BelegDifference(field="amount", app=_show(typed[key]), elster=_show(elster[key]))]
                if differs
                else []
            )
            items.append(
                BelegItem(
                    kind="benefit",
                    outcome="differs" if differs else "confirmed",
                    owner=owner,
                    fetched_ids=sources[key],
                    app_ids=rows[key],
                    label=label,
                    differences=diff,
                    kept=differs
                    and all(any((f, r) in kept for r in rows[key]) for f in sources[key]),
                    values=values,
                    negative=elster[key] < 0,
                )
            )
        elif key in elster:
            items.append(
                BelegItem(
                    kind="benefit",
                    outcome="proposed",
                    owner=owner,
                    fetched_ids=sources[key],
                    label=label,
                    values=values,
                    negative=elster[key] < 0,
                )
            )
        elif owner in fetched_owners:
            items.append(
                BelegItem(
                    kind="benefit",
                    outcome="missing_at_elster",
                    owner=owner,
                    app_ids=rows[key],
                    label=label,
                    values=values,
                )
            )
    return items


def identity_differences(current: MasterFields | None, fetched: MasterFields) -> list[str]:
    """The master data fields ELSTER states that the identity lacks or holds otherwise."""
    out = []
    for name in (*OWNER_MASTER_FIELDS, *HOUSEHOLD_MASTER_FIELDS):
        value = getattr(fetched, name)
        if value is None:
            continue
        mine = getattr(current, name) if current is not None else None
        if mine is None or str(mine).casefold() != str(value).casefold():
            out.append(name)
    return out


def _other_items(inputs: BelegCompareInputs) -> list[BelegItem]:
    items = []
    for f in inputs.fetched:
        p = f.parsed
        if p.kind == "master" and p.master is not None:
            fields = identity_differences(inputs.identities.get(f.owner), p.master)
            items.append(
                BelegItem(
                    kind="master",
                    outcome="identity_proposed" if fields else "confirmed",
                    owner=f.owner,
                    fetched_ids=[f.id],
                    identity_fields=fields,
                )
            )
        elif p.kind == "insurance":
            values = {}
            for line in p.insurance:
                total = Decimal(values.get(line.code, "0")) + line.amount
                values[line.code] = _show(total) or ""
            items.append(
                BelegItem(
                    kind="insurance",
                    outcome="shown",
                    owner=f.owner,
                    fetched_ids=[f.id],
                    values=values,
                )  # fmt: skip
            )
        elif p.kind in ("riester", "ruerup") and p.pension is not None:
            items.append(
                BelegItem(
                    kind=p.kind,
                    outcome="shown",
                    owner=f.owner,
                    fetched_ids=[f.id],
                    label=p.pension.provider,
                    values={
                        "amount": _show(p.pension.amount) or "",
                        "deduction_intended": _show(p.pension.deduction_intended) or "",
                    },
                )
            )
        elif p.kind == "unparsed":
            items.append(
                BelegItem(
                    kind="unparsed",
                    outcome="kept_unparsed",
                    owner=f.owner,
                    fetched_ids=[f.id],
                    label=p.type,
                )
            )
    return items


def compare(inputs: BelegCompareInputs) -> list[BelegItem]:
    """The year's comparison (the module docstring): wage certificates, benefits, then the
    certificates shown, proposed into the identity or kept unread."""
    kept = {(f, r) for f, r in inputs.kept}
    return [
        *_wage_items(inputs, kept),
        *_benefit_items(inputs, kept),
        *_other_items(inputs),
    ]


def pension_certificates(items: Iterable[BelegItem]) -> set[str]:
    """The pension kinds (riester, ruerup) a fetched certificate of the year claims, for §9's
    blocker; a Riester certificate that says no deduction is intended claims none."""
    return {
        i.kind
        for i in items
        if i.kind in ("riester", "ruerup") and i.values.get("deduction_intended") != "false"
    }
