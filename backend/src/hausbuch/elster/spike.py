"""The synthetic returns of phase 12 step 1 (the spike, §15 item 1): built by hand, not from
the mapping (that builder is step 2), and never from household data.

Every identity, address and amount here is invented. The tax number 198/113/10061 is one of
ELSTER's test tax numbers for Bavaria („verheiratet, rk, rk“, handbook 6.5.1, table 6-5), sent
to test tax office 9198 with the test mark 700000004, which ELSTER's server deletes on arrival
(handbook 6.5.5). The IBAN is the usual example IBAN with a valid check sum. The Hersteller-ID is
put in at run time: the published sample ID 74931 is blocked even for tests (handbook 6.5.3,
ERIC_IO_TESTHERSTELLERID_GESPERRT), so it is always the project's own, which is secret.

The field ids (Feldkennungen) and the element structure follow ELSTER's schema E10 of the year
(the files themselves stay out of this repository, D701).

Cases:
- `joint-base`: the joint return (Zusammenveranlagung, ESt 1 A with both persons) with Anlage N
  for person A and Anlage Vorsorgeaufwand: the smallest return of the household's shape;
- `joint-v`: the same plus one Anlage V (one flat, rent, interest, other costs, split 50/50);
- `broken`: `joint-base` with a 12-digit tax number in the Vorsatz, which ERiC must refuse;
- `elster-sample`: ELSTER's own example return of the year, read from the private ERiC image
  (`<eric root>/samples/est_e10_<year>.xml`), with the Hersteller-ID put in: the control case.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from xml.sax.saxutils import escape

SPIKE_YEARS = (2025, 2026)
TEST_MARK = "700000004"
TEST_TAX_OFFICE = "9198"
TEST_TAX_NUMBER = "9198011310061"  # 198/113/10061 in ELSTER's 13-digit form (Bavaria)
_HERSTELLER_ID = re.compile(r"[0-9]{1,10}")


@dataclass(frozen=True)
class SpikeCase:
    name: str
    description: str
    expect_ok: bool


CASES = {
    case.name: case
    for case in (
        SpikeCase("joint-base", "joint return: ESt 1 A, Anlage N (A), Vorsorgeaufwand", True),
        SpikeCase("joint-v", "joint-base plus one Anlage V", True),
        SpikeCase("broken", "joint-base with a 12-digit tax number (must fail)", False),
        SpikeCase("elster-sample", "ELSTER's own example return of the year (control)", True),
    )
}


class CaseUnavailable(Exception):
    """The case needs a file that is not on this machine (ELSTER's sample)."""


def data_type_version(year: int) -> str:
    return f"ESt_{year}"


def _header(hersteller_id: str) -> str:
    return f"""<TransferHeader version="11">
    <Verfahren>ElsterErklaerung</Verfahren>
    <DatenArt>ESt</DatenArt>
    <Vorgang>send-Auth</Vorgang>
    <Testmerker>{TEST_MARK}</Testmerker>
    <Empfaenger id="L"><Ziel>BY</Ziel></Empfaenger>
    <HerstellerID>{hersteller_id}</HerstellerID>
    <DatenLieferant>Hausbuch Spike</DatenLieferant>
    <Datei>
      <Verschluesselung>CMSEncryptedData</Verschluesselung>
      <Kompression>GZIP</Kompression>
      <TransportSchluessel/>
    </Datei>
  </TransferHeader>"""


_ESt1A = """<ESt1A>
          <Art_Erkl><E0100001>X</E0100001></Art_Erkl>
          <Allg>
            <A>
              <E0100401>14.03.1980</E0100401>
              <E0100201>Beispiel</E0100201>
              <E0100301>Alex</E0100301>
              <E0100402>03</E0100402>
              <E0100403>Ingenieur</E0100403>
              <E0101104>Teststraße</E0101104>
              <E0101206>12</E0101206>
              <E0100601>80331</E0100601>
              <E0100602>München</E0100602>
              <E0100701>01.06.2010</E0100701>
            </A>
            <Vlg_Art><E0101201>X</E0101201></Vlg_Art>
            <B>
              <E0101001>22.09.1982</E0101001>
              <E0100901>Beispiel</E0100901>
              <E0100801>Kim</E0100801>
              <E0101002>03</E0101002>
              <E0101003>Lehrerin</E0101003>
            </B>
            <BV>
              <E0102102>DE91100000000123456789</E0102102>
              <Kto_Inh><E0101601>X</E0101601></Kto_Inh>
            </BV>
          </Allg>
        </ESt1A>"""

_N = """<N>
          <Person>PersonA</Person>
          <ArbL>
            <LStB_1_5_Sum>
              <E0200002>4</E0200002>
              <E0200201>52000</E0200201>
              <E0200301>8120,40</E0200301>
              <E0200501>649,63</E0200501>
            </LStB_1_5_Sum>
          </ArbL>
        </N>"""

_V = """<V>
          <Laufende_Nummer_V>1</Laufende_Nummer_V>
          <Allg>
            <Lage>
              <E0700407>Beispielweg 5</E0700407>
              <E0700503>80335</E0700503>
              <E0700504>München</E0700504>
            </Lage>
            <Flaechen><E0700702>60</E0700702></Flaechen>
          </Allg>
          <Einn>
            <Mieteinn>
              <Whg>
                <Einz>
                  <E0701202>1. OG links</E0701202>
                  <E0700302>60,00</E0700302>
                  <E0700201>9600</E0700201>
                </Einz>
                <Sum><E0700206>9600</E0700206></Sum>
              </Whg>
            </Mieteinn>
            <Sum><E0701401>9600</E0701401></Sum>
          </Einn>
          <Wk>
            <Schuldzins>
              <Direkt>
                <E0704507>Beispielbank</E0704507>
                <E0704508>2400</E0704508>
              </Direkt>
              <Sum><E0703406>2400</E0703406></Sum>
            </Schuldzins>
            <Sonst>
              <Direkt>
                <E0707901>Hausgeld (nicht umlagefähig)</E0707901>
                <E0707902>1800</E0707902>
              </Direkt>
              <Sum><E0705607>1800</E0705607></Sum>
            </Sonst>
            <Se_WK><E0705701>4200</E0705701></Se_WK>
          </Wk>
          <Erm_Zuord_Ek>
            <E0701601>5400</E0701601>
            <E0701801>2700</E0701801>
            <E0701802>2700</E0701802>
          </Erm_Zuord_Ek>
        </V>"""

_VOR = """<VOR>
          <AVor>
            <Person>PersonA</Person>
            <E2000401>4836</E2000401>
            <E2000801>4836</E2000801>
          </AVor>
        </VOR>"""


def _vorsatz(year: int, tax_number: str) -> str:
    return f"""<Vorsatz>
          <Unterfallart>10</Unterfallart>
          <Vorgang>01</Vorgang>
          <StNr>{tax_number}</StNr>
          <Zeitraum>{year}</Zeitraum>
          <AbsName>Beispiel Alex</AbsName>
          <AbsStr>Teststraße 12</AbsStr>
          <AbsPlz>80331</AbsPlz>
          <AbsOrt>München</AbsOrt>
          <Copyright>Hausbuch</Copyright>
          <OrdNrArt>S</OrdNrArt>
          <Rueckuebermittlung><Bescheid>1</Bescheid><ArtRueckuebermittlung>INTERNET</ArtRueckuebermittlung></Rueckuebermittlung>
        </Vorsatz>"""


def _return(hersteller_id: str, year: int, forms: list[str], tax_number: str) -> str:
    body = "\n        ".join([*forms, _vorsatz(year, tax_number)])
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<Elster xmlns="http://www.elster.de/elsterxml/schema/v11">
  {_header(hersteller_id)}
  <DatenTeil>
    <Nutzdatenblock>
      <NutzdatenHeader version="11">
        <NutzdatenTicket>hausbuchspike{year}</NutzdatenTicket>
        <Empfaenger id="F">{TEST_TAX_OFFICE}</Empfaenger>
      </NutzdatenHeader>
      <Nutzdaten>
        <E10 xmlns="http://finkonsens.de/elster/elstererklaerung/est/e10/v{year}" version="{year}">
        {body}
        </E10>
      </Nutzdaten>
    </Nutzdatenblock>
  </DatenTeil>
</Elster>
"""


def sample_path(eric_home: str, year: int) -> str:
    """Where the private ERiC image keeps ELSTER's example return of the year
    (deploy/eric-image.sh): beside the library directory."""
    return os.path.join(os.path.dirname(eric_home.rstrip("/")), "samples", f"est_e10_{year}.xml")


def _sample(eric_home: str, year: int, hersteller_id: str) -> str:
    path = sample_path(eric_home, year)
    try:
        with open(path, encoding="utf-8") as handle:
            xml = handle.read()
    except OSError:
        raise CaseUnavailable(f"ELSTER's example return is not at {path}") from None
    xml, count = re.subn(
        r"<HerstellerID>.*?</HerstellerID>",
        f"<HerstellerID>{hersteller_id}</HerstellerID>",
        xml,
        count=1,
        flags=re.S,
    )
    if count != 1:
        raise CaseUnavailable("ELSTER's example return has no HerstellerID element")
    return xml


def build(name: str, *, hersteller_id: str, year: int = 2026, eric_home: str = "") -> str:
    """The case's whole ELSTER XML (TransferHeader, NutzdatenHeader, the return)."""
    if name not in CASES:
        raise KeyError(name)
    if year not in SPIKE_YEARS:
        raise ValueError(f"the spike builds the years {SPIKE_YEARS}")
    if not _HERSTELLER_ID.fullmatch(hersteller_id):
        raise ValueError("the Hersteller-ID is 1 to 10 digits")
    if name == "elster-sample":
        return _sample(eric_home, year, hersteller_id)
    forms = [_ESt1A, _N]
    if name == "joint-v":
        forms.append(_V)
    forms.append(_VOR)
    tax_number = TEST_TAX_NUMBER[:-1] if name == "broken" else TEST_TAX_NUMBER
    return _return(escape(hersteller_id), year, forms, tax_number)
