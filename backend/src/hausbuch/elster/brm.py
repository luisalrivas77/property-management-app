"""The Belegabruf's documents (phase-12.md §11, D698; handbook 45.2.6.0 chapter 9.9 and
9.2.4.2, the schemas of ElsterBRM's VaSt-Berechtigungsmanagement and ElsterDatenabholung 32):
the permission calls (SpezRechtAntrag v3, SpezRechtTeilnahme v1, SpezRechtFreischaltung v1,
SpezRechtListe v7) and the fetch's Anfrage (ElsterVaStDaten, Datenabholung version 32). The
runner builds the Abholung from the Anfrage's own document (runner.abholung_document).

Every call goes to ELSTER's central server (`Empfaenger id="L"`: CS) signed with a certificate
registered with an identification number (send-Auth). A test carries the test mark 370000001
(handbook table 6-7: the test case of the VaSt; 9.9.8: with it the code of an application is
e-mailed to the applicant instead of a letter to the data owner, so the e-mail address is
required then).
"""

from __future__ import annotations

from datetime import date
from xml.sax.saxutils import escape

TEST_MARK = "370000001"
TH_NAMESPACE = "http://www.elster.de/elsterxml/schema/v11"
VAST_NAMESPACE = "http://finkonsens.de/elster/elsterdatenabholung/v3"
RIGHT = "AbrufEBelege"
UNLIMITED = "9999-12-31"  # GueltigBis: the permission does not end on its own
PRODUCT = "Hausbuch"

# data type → (procedure, the version the data type's element carries, the data type version
# ERiC takes; Datenartversionmatrix of 45.2.6.0)
DATA_TYPES: dict[str, tuple[str, str, str]] = {
    "SpezRechtAntrag": ("ElsterBRM", "3", "SpezRechtAntrag"),
    "SpezRechtTeilnahme": ("ElsterBRM", "1", "SpezRechtTeilnahme"),
    "SpezRechtFreischaltung": ("ElsterBRM", "1", "SpezRechtFreischaltung"),
    "SpezRechtListe": ("ElsterBRM", "7", "SpezRechtListe"),
    "ElsterVaStDaten": ("ElsterDatenabholung", "32", "ElsterVaStDaten_32"),
}


def _leaf(tag: str, value: str) -> str:
    return f"<{tag}>{escape(value)}</{tag}>"


def document(data_type: str, payload: str, *, hersteller_id: str, supplier: str, test: bool) -> str:
    """One ELSTER document of the data type with the payload as its one Nutzdaten."""
    procedure, _, _ = DATA_TYPES[data_type]
    mark = _leaf("Testmerker", TEST_MARK) if test else ""
    return (
        "<?xml version='1.0' encoding='UTF-8'?>\n"
        f'<Elster xmlns="{TH_NAMESPACE}"><TransferHeader version="11">'
        f"{_leaf('Verfahren', procedure)}{_leaf('DatenArt', data_type)}"
        f"{_leaf('Vorgang', 'send-Auth')}{mark}"
        '<Empfaenger id="L"><Ziel>CS</Ziel></Empfaenger>'
        f"{_leaf('HerstellerID', hersteller_id)}{_leaf('DatenLieferant', supplier[:45])}"
        "<Datei><Verschluesselung>CMSEncryptedData</Verschluesselung>"
        "<Kompression>GZIP</Kompression><TransportSchluessel/></Datei>"
        "</TransferHeader><DatenTeil><Nutzdatenblock>"
        '<NutzdatenHeader version="11"><NutzdatenTicket>1</NutzdatenTicket>'
        '<Empfaenger id="L">CS</Empfaenger>'
        f"<Hersteller>{_leaf('ProduktName', PRODUCT)}{_leaf('ProduktVersion', '1')}</Hersteller>"
        "</NutzdatenHeader>"
        f"<Nutzdaten>{payload}</Nutzdaten></Nutzdatenblock></DatenTeil></Elster>\n"
    )


def data_type_version(data_type: str) -> str:
    return DATA_TYPES[data_type][2]


def _version(data_type: str) -> str:
    return DATA_TYPES[data_type][1]


def teilnahme(*, email: str | None, reference: str | None) -> str:
    """SpezRechtTeilnahme: the certificate holder's own certificates (approved at once,
    9.9.1.4)."""
    parts = [_leaf("Recht", RIGHT)]
    if reference:
        parts.append(_leaf("DateninhaberOrdnungsbegriff", reference[:30]))
    if email:
        parts.append(_leaf("DatenabruferMail", email))
    return f'<SpezRechtTeilnahme version="{_version("SpezRechtTeilnahme")}">{"".join(parts)}' + (
        "</SpezRechtTeilnahme>"
    )


def antrag(*, idnr: str, birth_date: date, email: str | None, reference: str | None) -> str:
    """SpezRechtAntrag: another person's certificates, every year, without an end (9.9.1.3).
    Approved by the data owner in her own Mein ELSTER, or by the letter's code
    (Ersatzverfahren, SpezRechtFreischaltung) when she has no account registered with her
    identification number."""
    parts = [
        _leaf("DateninhaberIdNr", idnr),
        _leaf("DateninhaberGeburtstag", birth_date.isoformat()),
        _leaf("Recht", RIGHT),
        _leaf("GueltigBis", UNLIMITED),
    ]
    if reference:
        parts.append(_leaf("DateninhaberOrdnungsbegriff", reference[:30]))
    if email:
        parts.append(_leaf("DatenabruferMail", email))
    parts.append("<Veranlagungszeitraum><Unbeschraenkt>true</Unbeschraenkt></Veranlagungszeitraum>")
    return f'<SpezRechtAntrag version="{_version("SpezRechtAntrag")}">{"".join(parts)}' + (
        "</SpezRechtAntrag>"
    )


def freischaltung(*, antrag_id: str, code: str) -> str:
    """SpezRechtFreischaltung: the letter's code for the application (9.9.1.5)."""
    return (
        f'<SpezRechtFreischaltung version="{_version("SpezRechtFreischaltung")}">'
        f"{_leaf('AntragsID', antrag_id)}{_leaf('Freischaltcode', code)}"
        "</SpezRechtFreischaltung>"
    )


def liste() -> str:
    """SpezRechtListe: every application this certificate made or was asked for (9.9.1.6)."""
    return f'<SpezRechtListe version="{_version("SpezRechtListe")}"/>'


def anfrage(*, idnr: str, tax_year: int) -> str:
    """The fetch's Anfrage: which certificates ELSTER holds for the person and year."""
    return (
        f'<Datenabholung xmlns="{VAST_NAMESPACE}" version="{_version("ElsterVaStDaten")}">'
        f'<Anfrage idnr="{escape(idnr)}" veranlagungsjahr="{tax_year}"/></Datenabholung>'
    )
