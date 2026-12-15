/*
 * A stand-in for ERiC's libericapi.so, written for Hausbuch's tests (not ELSTER's code): the
 * functions the runner calls, with the signatures of ericapi.h (45.2.6.0) and the parameter
 * checks of the handbook's table 6-2, so the runner's ctypes layer is exercised on any
 * machine with a C compiler (ERiC itself runs only on x86_64, phase-12.md D688).
 *
 * Behaviour: a return whose <StNr> does not have 13 digits fails the "plausibility check"
 * (610001002) with one FehlerRegelpruefung for the field StNr; the PIN of the certificate must
 * be 123456; a send answers the transfer ticket "mockticket"; a print writes a small PDF.
 * EricPruefeZertifikatPin accepts the PIN 123456 on the signature key (0) of a readable file
 * and EricHoleZertifikatEigenschaften answers the handbook's example properties (a 12-digit
 * UTCTime, a personal certificate registered with the identification number).
 * EricInitialisiere writes a line to stdout on purpose: the runner must keep it out of its
 * JSON answer.
 *
 * The Belegabruf (data types SpezRecht… and ElsterVaStDaten_32, a signed send): an Antrag
 * answers the application "mockantrag1" open, with a letter's code (the runner must drop
 * it); a Freischaltung, a Teilnahme and a Liste answer it approved; an Anfrage lists two
 * certificates ("mockbelegA" VaSt_LStB, "mockbelegB" VaSt_Pers2); an Abholung hands over the
 * package of each id it names, and EricDekodiereDaten turns a package "PKG-A"/"PKG-B" into an
 * invented certificate under the PIN 123456.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define ERIC_OK 0
#define ERIC_GLOBAL_PRUEF_FEHLER 610001002
#define ERIC_GLOBAL_UNGUELTIGER_PARAMETER 610001034
#define ERIC_GLOBAL_UNGUELTIGE_PARAMETER_VERSION 610001080
#define MOCK_CERT_ERROR 610201016
#define MOCK_PIN_ERROR 610201014
#define ERIC_CRYPT_E_PIN_WRONG 610201106

#define ERIC_VALIDIERE (1u << 1)
#define ERIC_SENDE (1u << 2)
#define ERIC_DRUCKE (1u << 5)
#define ERIC_PRUEFE_HINWEISE (1u << 7)
#define ERIC_VALIDIERE_OHNE_FREIGABEDATUM (1u << 8)

typedef struct {
    char *data;
    uint32_t length;
} Buffer;

typedef struct {
    uint32_t version;
    uint32_t vorschau;
    uint32_t duplexDruck;
    const char *pdfName;
    const char *fussText;
    void *pdfCallback;
    void *pdfCallbackBenutzerdaten;
} eric_druck_parameter_t;

typedef struct {
    uint32_t version;
    uint32_t zertifikatHandle;
    const char *pin;
} eric_verschluesselungs_parameter_t;

static int initialised = 0;

static void put(Buffer *buffer, const char *text) {
    size_t length = strlen(text);
    free(buffer->data);
    buffer->data = malloc(length + 1);
    memcpy(buffer->data, text, length + 1);
    buffer->length = (uint32_t)length;
}

int EricInitialisiere(const char *pluginPfad, const char *logPfad) {
    if (initialised || pluginPfad == NULL) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    initialised = 1;
    printf("mock ERiC noise on stdout\n");
    fflush(stdout);
    if (logPfad != NULL) {
        char path[4096];
        snprintf(path, sizeof path, "%s/eric.log", logPfad);
        FILE *log = fopen(path, "a");
        if (log != NULL) {
            fputs("mock eric.log line\n", log);
            fclose(log);
        }
    }
    return ERIC_OK;
}

int EricBeende(void) {
    if (!initialised) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    initialised = 0;
    return ERIC_OK;
}

Buffer *EricRueckgabepufferErzeugen(void) { return calloc(1, sizeof(Buffer)); }

int EricRueckgabepufferFreigeben(Buffer *buffer) {
    if (buffer == NULL) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    free(buffer->data);
    free(buffer);
    return ERIC_OK;
}

const char *EricRueckgabepufferInhalt(Buffer *buffer) {
    return buffer != NULL && buffer->data != NULL ? buffer->data : "";
}

uint32_t EricRueckgabepufferLaenge(Buffer *buffer) { return buffer != NULL ? buffer->length : 0; }

#ifndef MOCK_WITHOUT_VERSION
int EricVersion(Buffer *buffer) {
    if (!initialised || buffer == NULL) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    put(buffer,
        "<EricVersion xmlns=\"http://www.elster.de/EricXML/1.0/EricVersion\">"
        "<Bibliothek><Name>libericapi.so</Name><Produktversion>mock-1.0</Produktversion>"
        "</Bibliothek></EricVersion>");
    return ERIC_OK;
}
#endif /* MOCK_WITHOUT_VERSION: a library missing a symbol the runner binds */

int EricHoleFehlerText(int code, Buffer *buffer) {
    char text[64];
    if (buffer == NULL) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    if (code == ERIC_OK) {
        put(buffer, "Verarbeitung fehlerfrei.");
    } else {
        snprintf(text, sizeof text, "Mock-Fehler %d", code);
        put(buffer, text);
    }
    return ERIC_OK;
}

int EricGetHandleToCertificate(uint32_t *hToken, uint32_t *iInfoPinSupport, const char *path) {
    if (!initialised || hToken == NULL || path == NULL) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    if (access(path, R_OK) != 0) return MOCK_CERT_ERROR;
    *hToken = 7;
    if (iInfoPinSupport != NULL) *iInfoPinSupport = 1;
    return ERIC_OK;
}

int EricCloseHandleToCertificate(uint32_t hToken) {
    return hToken == 7 ? ERIC_OK : ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
}

int EricPruefeZertifikatPin(const char *path, const char *pin, uint32_t keyType) {
    if (!initialised || path == NULL || pin == NULL || keyType != 0)
        return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    if (access(path, R_OK) != 0) return MOCK_CERT_ERROR;
    return strcmp(pin, "123456") == 0 ? ERIC_OK : ERIC_CRYPT_E_PIN_WRONG;
}

int EricHoleZertifikatEigenschaften(uint32_t hToken, const char *pin, Buffer *buffer) {
    if (!initialised || hToken != 7 || buffer == NULL) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    if (pin == NULL || strcmp(pin, "123456") != 0) return ERIC_CRYPT_E_PIN_WRONG;
    put(buffer,
        "<EricHoleZertifikatEigenschaften xmlns=\"http://www.elster.de/EricXML/2.0/"
        "EricHoleZertifikatEigenschaften\"><Signaturzertifikateigenschaften>"
        "<AusgestelltAm>260817152116Z</AusgestelltAm><GueltigBis>290817152116Z</GueltigBis>"
        "<Subjekt><Info><Name>CN</Name><Wert>1000872896</Wert></Info></Subjekt>"
        "<Identifikationsmerkmaltyp>Identifikationsnummer</Identifikationsmerkmaltyp>"
        "<Registrierertyp>Person</Registrierertyp><TokenTyp>Software</TokenTyp>"
        "<Testzertifikat>true</Testzertifikat></Signaturzertifikateigenschaften>"
        "<Verschluesselungszertifikateigenschaften><GueltigBis>290817152116Z</GueltigBis>"
        "</Verschluesselungszertifikateigenschaften></EricHoleZertifikatEigenschaften>");
    return ERIC_OK;
}

static int tax_number_digits(const char *data) {
    const char *start = strstr(data, "<StNr>");
    int digits = 0;
    if (start == NULL) return 0;
    for (start += 6; *start >= '0' && *start <= '9'; start++) digits++;
    return digits;
}

#define TH "<Elster xmlns=\"http://www.elster.de/elsterxml/schema/v11\"><TransferHeader>" \
           "<TransferTicket>mockticket</TransferTicket><RC><Rueckgabe><Code>0</Code>" \
           "<Text>ok</Text></Rueckgabe></RC></TransferHeader><DatenTeil><Nutzdatenblock>" \
           "<Nutzdaten>"
#define TAIL "</Nutzdaten></Nutzdatenblock></DatenTeil></Elster>"
#define VAST "<Datenabholung xmlns=\"http://finkonsens.de/elster/elsterdatenabholung/v3\" " \
             "version=\"32\">"

static int belegabruf(const char *data, const char *type, int send, Buffer *rueckgabe,
                      Buffer *server) {
    char text[2048];
    if (!send || server == NULL) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    put(rueckgabe, "<EricBearbeiteVorgang xmlns=\"http://www.elster.de/EricXML/1.2/"
                   "EricBearbeiteVorgang\"><Erfolg/></EricBearbeiteVorgang>");
    if (strcmp(type, "SpezRechtAntrag") == 0) {
        put(server, TH "<SpezRechtAntrag version=\"3\"><DateninhaberIdNr>99999999999"
                       "</DateninhaberIdNr><AntragAntwort><AntragsID>mockantrag1</AntragsID>"
                       "<GenehmigenBis>2027-03-31</GenehmigenBis><AntragsStatus>offen"
                       "</AntragsStatus><Freischaltcode>MOCK-CODE-0001</Freischaltcode>"
                       "</AntragAntwort></SpezRechtAntrag>" TAIL);
    } else if (strncmp(type, "SpezRecht", 9) == 0) {
        put(server, TH "<SpezRechtListe version=\"7\"><Antrag><AntragsID>mockantrag1"
                       "</AntragsID><AntragsStatus>genehmigt</AntragsStatus></Antrag>"
                       "</SpezRechtListe>" TAIL);
    } else if (strstr(data, "<Anfrage ") != NULL) {
        put(server, TH VAST "<Anfrage idnr=\"99999999999\" veranlagungsjahr=\"2026\">"
                       "<Id id=\"mockbelegA\" groesse=\"1\" belegart=\"VaSt_LStB\" "
                       "hashwert=\"aa\" schemaversion=\"202601\"/>"
                       "<Id id=\"mockbelegB\" groesse=\"1\" belegart=\"VaSt_Pers2\" "
                       "hashwert=\"bb\" schemaversion=\"1\"/></Anfrage></Datenabholung>" TAIL);
    } else {
        snprintf(text, sizeof text, TH "%s%s%s</Datenabholung>" TAIL, VAST,
                 strstr(data, "id=\"mockbelegA\"") != NULL
                     ? "<Abholung id=\"mockbelegA\"><Datenpaket>PKG-A</Datenpaket></Abholung>"
                     : "",
                 strstr(data, "id=\"mockbelegB\"") != NULL
                     ? "<Abholung id=\"mockbelegB\"><Datenpaket>PKG-B</Datenpaket></Abholung>"
                     : "");
        put(server, text);
    }
    return ERIC_OK;
}

int EricDekodiereDaten(uint32_t hToken, const char *pin, const char *base64, Buffer *buffer) {
    if (!initialised || hToken != 7 || base64 == NULL || buffer == NULL)
        return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    if (pin == NULL || strcmp(pin, "123456") != 0) return ERIC_CRYPT_E_PIN_WRONG;
    if (strcmp(base64, "PKG-A") == 0) {
        put(buffer, "<VaSt_LStB version=\"202601\"><ArbGName>Mock GmbH</ArbGName>"
                    "<Besteuerungsgrund><BruttoArbLohn>1000.00</BruttoArbLohn>"
                    "</Besteuerungsgrund></VaSt_LStB>");
    } else if (strcmp(base64, "PKG-B") == 0) {
        put(buffer, "<VaSt_Pers2 version=\"1\"><Religion>rk</Religion></VaSt_Pers2>");
    } else {
        return 610001013; /* a package the mock does not know */
    }
    return ERIC_OK;
}

int EricBearbeiteVorgang(const char *datenpuffer, const char *datenartVersion,
                         uint32_t flags, const eric_druck_parameter_t *druck,
                         const eric_verschluesselungs_parameter_t *crypto, Buffer *rueckgabe,
                         Buffer *serverantwort) {
    int validate = (flags & ERIC_VALIDIERE) != 0;
    int without_date = (flags & ERIC_VALIDIERE_OHNE_FREIGABEDATUM) != 0;
    int send = (flags & ERIC_SENDE) != 0;
    if (!initialised || datenpuffer == NULL || datenartVersion == NULL || rueckgabe == NULL)
        return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    if (validate == without_date) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    if (send && (without_date || (flags & ERIC_PRUEFE_HINWEISE) || crypto == NULL ||
                 serverantwort == NULL))
        return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    if (!send && crypto != NULL) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    if (((flags & ERIC_DRUCKE) != 0) != (druck != NULL)) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    if (druck != NULL && (druck->version != 4 || druck->pdfName == NULL ||
                          druck->vorschau != (send ? 0u : 1u)))
        return ERIC_GLOBAL_UNGUELTIGE_PARAMETER_VERSION;
    if (crypto != NULL) {
        if (crypto->version != 3 || crypto->zertifikatHandle != 7)
            return ERIC_GLOBAL_UNGUELTIGE_PARAMETER_VERSION;
        if (crypto->pin == NULL || strcmp(crypto->pin, "123456") != 0) return MOCK_PIN_ERROR;
    }
    if (strncmp(datenartVersion, "SpezRecht", 9) == 0 ||
        strcmp(datenartVersion, "ElsterVaStDaten_32") == 0)
        return belegabruf(datenpuffer, datenartVersion, send, rueckgabe, serverantwort);
    if (strncmp(datenartVersion, "ESt_", 4) != 0) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
    if (tax_number_digits(datenpuffer) != 13) {
        put(rueckgabe,
            "<EricBearbeiteVorgang xmlns=\"http://www.elster.de/EricXML/1.2/EricBearbeiteVorgang\">"
            "<FehlerRegelpruefung><Nutzdatenticket>t</Nutzdatenticket>"
            "<Feldidentifikator>StNr</Feldidentifikator><RegelName>Mock_StNr</RegelName>"
            "<FachlicheFehlerId>100000013</FachlicheFehlerId><Text>13 Ziffern</Text>"
            "</FehlerRegelpruefung></EricBearbeiteVorgang>");
        return ERIC_GLOBAL_PRUEF_FEHLER;
    }
    put(rueckgabe,
        "<EricBearbeiteVorgang xmlns=\"http://www.elster.de/EricXML/1.2/EricBearbeiteVorgang\">"
        "<Erfolg><Telenummer>1</Telenummer></Erfolg></EricBearbeiteVorgang>");
    if (druck != NULL) {
        FILE *pdf = fopen(druck->pdfName, "wb");
        if (pdf == NULL) return ERIC_GLOBAL_UNGUELTIGER_PARAMETER;
        fputs("%PDF-1.4\n% mock\n%%EOF\n", pdf);
        fclose(pdf);
    }
    if (send) {
        put(serverantwort,
            "<Elster xmlns=\"http://www.elster.de/elsterxml/schema/v11\"><TransferHeader>"
            "<TransferTicket>mockticket</TransferTicket><RC><Rueckgabe><Code>0</Code>"
            "<Text>angenommen</Text></Rueckgabe></RC></TransferHeader></Elster>");
    }
    return ERIC_OK;
}
