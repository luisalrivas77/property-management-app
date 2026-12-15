"""The federal state of a tax office (docs/phases/phase-12.md §3, the transfer header's
`Empfaenger/Ziel`): ELSTER's four-digit Bundesfinanzamtsnummer starts with the state's own
digits. Pure data; a number outside the list is no state (a gap, never a guess).

Q-O435 (phase 12 step 3, 15 Dec 2026): checked against ERiC 45.2.6.0's own office list
(`Finanzamtsdaten.ods` in the release's documentation, data of 16 Nov 2026, 747 offices): every
office's number starts with one of these prefixes and its state is the one listed; no prefix
changed. 54, 55 and 56 hold ELSTER's test offices only (NW); 91 and 92 are Bavaria's two
ranges."""

STATE_BY_PREFIX = {
    "10": "SL",
    "11": "BE",
    "21": "SH",
    "22": "HH",
    "23": "NI",
    "24": "HB",
    "26": "HE",
    "27": "RP",
    "28": "BW",
    "30": "BB",
    "31": "ST",
    "32": "SN",
    "40": "MV",
    "41": "TH",
    "51": "NW",
    "52": "NW",
    "53": "NW",
    "54": "NW",
    "55": "NW",
    "56": "NW",
    "91": "BY",
    "92": "BY",
}


def state_of(tax_office: str | None) -> str | None:
    """9198 → BY; None for no office or one of no known state."""
    return STATE_BY_PREFIX.get(tax_office[:2]) if tax_office else None
