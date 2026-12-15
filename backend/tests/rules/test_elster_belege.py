"""Phase 12 §11 (D698): the Belegabruf read and compared by code, rules/tax/elster/belege.py.

The comparison runs against elster_belege.yaml (the contract, step 0); the reading against
invented certificates in ELSTER's documented shape (Zuordnungsinformationen of 45.2.6.0).
Every name and number here is invented; the identification numbers are placeholders."""

from datetime import date
from decimal import Decimal

import fixture_models_phase12 as phase12
import pytest

from hausbuch.rules.tax.elster import belege
from hausbuch.schemas.elster_belege import (
    AppBenefitRow,
    AppWageRow,
    BelegCompareInputs,
    BookedBenefitSum,
    FetchedBeleg,
    MasterFields,
    ParsedBeleg,
    WageFields,
)

FIXTURE = phase12.load("elster_belege")
CASES = {c.name: c for c in FIXTURE.cases}
KIND = {
    "VaSt_LStB": "wage",
    "VaSt_LErsL": "benefit",
    "VaSt_Pers1": "master",
    "VaSt_Pers2": "master",
}


def _wage_fields(row) -> WageFields:
    period = row.period or (None, None)
    return WageFields(
        employer=row.employer,
        period_from=period[0],
        period_to=period[1],
        gross=row.gross,
        income_tax=row.income_tax,
    )


def _parsed(f) -> ParsedBeleg:
    kind = KIND.get(f.type, "unparsed")
    if kind == "wage":
        return ParsedBeleg(type=f.type, kind="wage", wage=_wage_fields(f))
    if kind == "benefit":
        return ParsedBeleg(
            type=f.type,
            kind="benefit",
            benefits=[{"benefit": f.benefit, "label": f.benefit, "amount": f.amount}],
        )
    if kind == "master":
        return ParsedBeleg(type=f.type, kind="master", master=MasterFields(**f.master_data))
    return ParsedBeleg(type=f.type, kind="unparsed")


def inputs_of(case) -> BelegCompareInputs:
    return BelegCompareInputs(
        fetched=[FetchedBeleg(id=f.id, owner=f.owner, parsed=_parsed(f)) for f in case.fetched],
        wage_rows=[
            AppWageRow(id=r.id, owner=r.owner, fields=_wage_fields(r))
            for r in case.app
            if r.kind == "wage_certificate"
        ],
        benefit_rows=[
            AppBenefitRow(id=r.id, owner=r.owner, benefit=r.benefit, amount=r.amount)
            for r in case.app
            if r.kind == "replacement_income"
        ],
        booked=[
            BookedBenefitSum(owner=r.owner, benefit=r.benefit, booked=r.booked)
            for r in case.app
            if r.kind == "replacement_income" and r.booked is not None
        ],
        # every case's owners have a completed fetch of the year
        fetched_owners=["A", "B"],
    )


@pytest.mark.parametrize("name", sorted(CASES))
def test_fixture_case(name):
    case = CASES[name]
    inputs = inputs_of(case)
    before = inputs.model_dump()
    items = belege.compare(inputs)
    got = {
        (tuple(i.fetched_ids), tuple(i.app_ids), i.outcome): i
        for i in items
        if i.outcome != "confirmed" or i.kind != "master"
    }
    want = {
        (
            (o.fetched,) if o.fetched else (),
            (o.app,) if o.app else (),
            o.outcome,
        ): o
        for o in case.outcomes
    }
    assert set(got) == set(want)
    for key, o in want.items():
        item = got[key]
        diffs = {(d.field, Decimal(d.app), Decimal(d.elster)) for d in item.differences}
        assert diffs == {(d.field, d.app, d.elster) for d in o.differences}
        assert set(item.identity_fields) == set(o.identity_fields)
    if any(o.app_row_unchanged for o in case.outcomes):
        assert inputs.model_dump() == before  # the comparison never changes the app's rows


def test_kept_difference_is_marked_kept():
    case = CASES["wage_certificate_differs_shows_both"]
    inputs = inputs_of(case).model_copy(update={"kept": [("f1", "w1")]})
    (item,) = belege.compare(inputs)
    assert item.outcome == "differs" and item.kept


def test_missing_at_elster_needs_a_completed_fetch():
    case = CASES["missing_at_elster_is_a_note"]
    inputs = inputs_of(case).model_copy(update={"fetched_owners": []})
    assert belege.compare(inputs) == []


def test_benefit_differs_and_missing():
    inputs = BelegCompareInputs(
        fetched=[
            FetchedBeleg(
                id="f1",
                owner="B",
                parsed=ParsedBeleg(
                    type="VaSt_LErsL",
                    kind="benefit",
                    benefits=[
                        {
                            "benefit": "krankengeld",
                            "label": "Krankengeld",
                            "amount": Decimal("900.00"),
                        }
                    ],  # fmt: skip
                ),
            )
        ],
        benefit_rows=[
            AppBenefitRow(id="r1", owner="B", benefit="krankengeld", amount=Decimal("850.00")),
            AppBenefitRow(id="r2", owner="A", benefit="elterngeld", amount=Decimal("100.00")),
        ],
        fetched_owners=["A", "B"],
    )
    items = {(i.owner, i.outcome): i for i in belege.compare(inputs)}
    assert items[("B", "differs")].differences[0].elster == "900.00"
    assert items[("A", "missing_at_elster")].app_ids == ["r2"]


# --- Reading ---------------------------------------------------------------------------------

LSTB_2026 = b"""<?xml version="1.0" encoding="UTF-8"?>
<VaSt_LStB xmlns="http://finkonsens.de/elster/elstervast/vastlstb/v202601" version="202601">
  <ArbGName>Beispiel Werke GmbH</ArbGName>
  <Eingangsdatum>15.02.2027 10:00:00</Eingangsdatum>
  <Allgemein><IdNr>01234567890</IdNr><Name>Muster</Name><Vorname>Ada</Vorname></Allgemein>
  <Zeitraum><Von>01.01.2026</Von><Bis>31.12.2026</Bis></Zeitraum>
  <Besteuerungsmerkmal>
    <ELStAM><GueltigAb>0101</GueltigAb><Steuerklasse><Klasse>3</Klasse></Steuerklasse></ELStAM>
    <ELStAM><GueltigAb>0107</GueltigAb>
      <Steuerklasse><Klasse>4</Klasse><Faktor>0.950</Faktor></Steuerklasse>
      <Kirchensteuerabzug><Konfession>ev</Konfession></Kirchensteuerabzug></ELStAM>
  </Besteuerungsmerkmal>
  <Besteuerungsgrund>
    <BruttoArbLohn>52000.00</BruttoArbLohn><LSteuer>7412.00</LSteuer><Soli>0.00</Soli>
    <ArbnKiSteuer>667.08</ArbnKiSteuer><ArbgAnteilRenVers>4836.00</ArbgAnteilRenVers>
    <ArbnAnteilRenVers>4836.00</ArbnAnteilRenVers><ArbnAnteilKrankVers>4264.00</ArbnAnteilKrankVers>
    <ArbnAnteilPflegVers>936.00</ArbnAnteilPflegVers><ArbnAnteilArblVers>676.00</ArbnAnteilArblVers>
    <StFreiGeKrankVers>4264.00</StFreiGeKrankVers><ArbgAnteilBerufsVers>10.00</ArbgAnteilBerufsVers>
  </Besteuerungsgrund>
</VaSt_LStB>"""

LSTB_2025 = b"""<VaSt_LStB xmlns="http://finkonsens.de/elster/elstervast/vastlstb/v202501"
  version="202501"><ArbGName>Alt GmbH</ArbGName>
  <Dauer><Jahr>2025</Jahr><Anfang>0103</Anfang><Ende>3009</Ende></Dauer>
  <Besteuerungsgrund><BruttoArbLohn>-120.50</BruttoArbLohn></Besteuerungsgrund>
</VaSt_LStB>"""

LERSL = b"""<VaSt_LErsL xmlns="urn:x" version="202601"><Zuflussjahr>2026</Zuflussjahr>
  <LeistungsEmpfaenger><IdNr>01234567890</IdNr></LeistungsEmpfaenger>
  <Leistung><Betrag>1200.50</Betrag><Art>Krankengeld</Art>
    <LeistungsPflichtiger><Name>Kasse</Name>
      <Zeitraum><Beginn>20260203</Beginn><Ende>20260628</Ende></Zeitraum>
      <Zeitraum><Beginn>20260703</Beginn><Ende>20261128</Ende></Zeitraum>
    </LeistungsPflichtiger></Leistung>
  <Leistung><Betrag>300.00</Betrag><Art>Insolvenzgeld</Art></Leistung>
</VaSt_LErsL>"""

PERS1 = b"""<VaSt_Pers1 xmlns="urn:x" version="4"><Inhaber><NatPers>
  <QuellHinweis>01</QuellHinweis><Vorname>Ada</Vorname><Name>Muster</Name>
  <GebDat>19880412</GebDat><SteuerIDs><PersIdNr>01234567890</PersIdNr></SteuerIDs>
  <AdrKette><StrAdr><Str>Beispielweg</Str><HausNr>7</HausNr><Plz>12345</Plz>
  <Ort>Musterstadt</Ort></StrAdr></AdrKette>
  <BankKonto><IBAN>DE00123456780000000000</IBAN></BankKonto></NatPers></Inhaber>
</VaSt_Pers1>"""

RIE = b"""<VaSt_RIE xmlns="urn:x" version="202601"><BetroffenerFall><Meldejahr>2026</Meldejahr>
  <NatPerson><IdNr>01234567890</IdNr></NatPerson></BetroffenerFall>
  <Versicherung><Name>Vorsorge AG</Name></Versicherung>
  <Vertragsdaten><BeitragsDaten><BetragArt>Eigenbeitrag</BetragArt><Betrag>175.00</Betrag>
  </BeitragsDaten><BeitragsDaten><Betrag>25.00</Betrag></BeitragsDaten></Vertragsdaten>
</VaSt_RIE>"""


def test_parse_wage_certificate_2026():
    p = belege.parse("VaSt_LStB", LSTB_2026)
    assert p.kind == "wage" and p.tax_year == 2026
    w = p.wage
    assert w.employer == "Beispiel Werke GmbH"
    assert (w.period_from, w.period_to) == (date(2026, 1, 1), date(2026, 12, 31))
    assert (w.tax_class, w.tax_class_factor, w.church_tax_marked) == (4, True, True)
    assert w.gross == Decimal("52000.00") and w.income_tax == Decimal("7412.00")
    assert w.church_tax == Decimal("667.08") and w.subsidy_health == Decimal("4264.00")
    assert w.church_tax_spouse == Decimal("0.00")  # a line not listed is 0
    assert p.idnr.get_secret_value() == "01234567890"


def test_identification_number_is_never_dumped():
    p = belege.parse("VaSt_LStB", LSTB_2026)
    assert "01234567890" not in p.model_dump_json()
    assert "01234567890" not in repr(p)
    assert "idnr" not in p.model_dump()


def test_parse_wage_certificate_2025_period_and_negative():
    p = belege.parse("VaSt_LStB", LSTB_2025)
    assert (p.wage.period_from, p.wage.period_to) == (date(2025, 3, 1), date(2025, 9, 30))
    assert p.wage.gross == Decimal("-120.50") and p.wage.tax_class is None
    inputs = BelegCompareInputs(
        fetched=[FetchedBeleg(id="f", owner="A", parsed=p)], fetched_owners=["A"]
    )
    (item,) = belege.compare(inputs)
    assert item.outcome == "proposed" and item.negative


def test_parse_benefits():
    p = belege.parse("VaSt_LErsL", LERSL)
    assert p.tax_year == 2026
    assert [(b.benefit, b.amount) for b in p.benefits] == [
        ("krankengeld", Decimal("1200.50")),
        ("other", Decimal("300.00")),
    ]
    assert (p.benefits[0].period_from, p.benefits[0].period_to) == (
        date(2026, 2, 3),
        date(2026, 11, 28),
    )


def test_parse_master_data_leaves_the_bank_account_out():
    p = belege.parse("VaSt_Pers1", PERS1)
    m = p.master
    assert (m.last_name, m.first_name, m.birth_date) == ("Muster", "Ada", date(1988, 4, 12))
    assert (m.street, m.house_number, m.postcode, m.city) == (
        "Beispielweg",
        "7",
        "12345",
        "Musterstadt",
    )
    assert "DE00" not in p.model_dump_json()


def test_parse_religion_letters():
    xml = b'<VaSt_Pers2 version="1"><IdNr>01234567890</IdNr><Religion>rk</Religion></VaSt_Pers2>'
    assert belege.parse("VaSt_Pers2", xml).master.religion == "03"
    none = b'<VaSt_Pers2 version="1"><Religion>--</Religion></VaSt_Pers2>'
    assert belege.parse("VaSt_Pers2", none).master.religion == "11"


def test_parse_riester_sums_contributions():
    p = belege.parse("VaSt_RIE", RIE)
    assert p.kind == "riester" and p.pension.amount == Decimal("200.00")
    items = belege.compare(BelegCompareInputs(fetched=[FetchedBeleg(id="f", owner="A", parsed=p)]))
    assert belege.pension_certificates(items) == {"riester"}


def test_riester_without_intended_deduction_claims_nothing():
    no = b"<Vertragsdaten><SteuerlBerueckAV>Nein</SteuerlBerueckAV>"
    xml = RIE.replace(b"<Vertragsdaten>", no)
    p = belege.parse("VaSt_RIE", xml)
    items = belege.compare(BelegCompareInputs(fetched=[FetchedBeleg(id="f", owner="A", parsed=p)]))
    assert belege.pension_certificates(items) == set()


@pytest.mark.parametrize(
    ("beleg_type", "xml"),
    [
        ("VaSt_LStB", b"not xml"),
        ("VaSt_LStB", LSTB_2026.replace(b'version="202601"', b'version="203001"')),
        ("VaSt_VWL", b'<VaSt_VWL version="202601"/>'),
        ("VaSt_LStB", b'<VaSt_LErsL version="202601"/>'),
    ],
)
def test_unknown_is_kept_unparsed(beleg_type, xml):
    p = belege.parse(beleg_type, xml)
    assert p.kind == "unparsed"
    items = belege.compare(BelegCompareInputs(fetched=[FetchedBeleg(id="f", owner="A", parsed=p)]))
    assert [i.outcome for i in items] == ["kept_unparsed"]


def test_match_prefers_period_and_employer():
    def row(i, employer, start, end):
        return AppWageRow(
            id=i,
            owner="A",
            fields=WageFields(employer=employer, period_from=start, period_to=end),
        )

    def fetched(i, employer, start, end):
        return FetchedBeleg(
            id=i,
            owner="A",
            parsed=ParsedBeleg(
                type="VaSt_LStB",
                kind="wage",
                wage=WageFields(employer=employer, period_from=start, period_to=end),
            ),
        )

    jan, jun, jul, dec = date(2026, 1, 1), date(2026, 6, 30), date(2026, 7, 1), date(2026, 12, 31)
    pairs, left_f, left_r = belege.match_wages(
        [fetched("f1", "MUSTER  gmbh", jan, jun), fetched("f2", "Andere AG", jul, dec)],
        [row("w2", "Andere AG", jul, dec), row("w1", "Muster GmbH", jan, jun)],
    )
    assert {(f.id, r.id) for f, r in pairs} == {("f1", "w1"), ("f2", "w2")}
    assert left_f == [] and left_r == []
