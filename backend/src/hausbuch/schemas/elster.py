"""Phase 12: filing the joint income tax return through ERiC (docs/phases/phase-12.md).

Step 0 (14 Dec 2026) defines the shapes; nothing here calls ERiC. The mapping of a form year
(`rules/tax/elster/<year>.yaml`, §7, D693, D702) is read from that release's
Jahresdokumentation (45.2.6.0 for 2026): each field carries ELSTER's own field id
(`Feldkennung`), the context path it sits in, its format letter and its e-Daten mark, beside
the Hausbuch key and the source the builder takes its value from. The builder (step 2) only
places figures the drafts already hold; it never recomputes one (§7).

What is stored (migration 0077, §8): one owner's certificate file and the identity data,
both AES-256-GCM like the bank PIN (D691, D692); every call to ELSTER as two append-only rows
(D695, D704); the confirmations and waivers bound to the hash of the XML (D694, D697). No
schema here carries a PIN, a certificate's bytes, the Hersteller-ID or an unmasked
identification number.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated, Literal, Self, get_args
from uuid import UUID

from pydantic import Field, SecretStr, field_validator, model_validator

from .common import Money, NonNegativeMoney, Schema, TaxYear
from .employment import AnlageNDraft, ReturnInputFact
from .tax import AnlageVDraft, SourceKind, SourceRef

# --- Forms ----------------------------------------------------------------------------


class ElsterForm(StrEnum):
    """The forms of the ESt return by ELSTER's own short names (the Jahresdokumentation's
    sheet names, §3a)."""

    VORSATZ = "Vorsatz"  # technical, mandatory: sender, tax office, tax number (§3a)
    EST1A = "ESt1A"  # Hauptvordruck
    N = "N"  # one per owner with pay (Person A / B)
    V = "V"  # one per property
    VOR = "VOR"  # Anlage Vorsorgeaufwand
    SA = "SA"  # Anlage Sonderausgaben
    HA_35A = "HA_35a"  # Anlage Haushaltsnahe Aufwendungen
    KIND = "Kind"  # one per child
    # D703 (Q-O420): built in step 2b; until then `planned` in the mapping
    AGB = "AgB"  # Anlage Außergewöhnliche Belastungen
    AV = "AV"  # Anlage AV (Riester)
    EST1A_U = "ESt1A_U"  # Anlage Unterhalt


# D687 as amended in step 0: the forms a 2026 mapping must fill (each has a field).
FORMS_OF_THE_RETURN: frozenset[ElsterForm] = frozenset(
    {
        ElsterForm.VORSATZ,
        ElsterForm.EST1A,
        ElsterForm.N,
        ElsterForm.V,
        ElsterForm.VOR,
        ElsterForm.SA,
        ElsterForm.HA_35A,
        ElsterForm.KIND,
        ElsterForm.EST1A_U,  # step 2c (D707)
    }
)
# D703: the forms Q-O420 adds, built in step 2b.
FORMS_PLANNED: frozenset[ElsterForm] = frozenset({ElsterForm.AGB, ElsterForm.AV})

FormRepeat = Literal["once", "per_owner", "per_property", "per_child"]
# How often a form occurs in one return (the Jahresdokumentation's „max. lfd. Nr.“).
FORM_REPEAT: dict[ElsterForm, FormRepeat] = {
    ElsterForm.VORSATZ: "once",
    ElsterForm.EST1A: "once",
    ElsterForm.N: "per_owner",
    ElsterForm.V: "per_property",
    ElsterForm.VOR: "once",
    ElsterForm.SA: "once",
    ElsterForm.HA_35A: "once",
    ElsterForm.KIND: "per_child",
    ElsterForm.AGB: "once",
    ElsterForm.AV: "once",
    ElsterForm.EST1A_U: "once",
}

# --- One field ------------------------------------------------------------------------

# ELSTER's format letters (the Jahresdokumentation's „Formatkennzeichen“; 45.2.6.0 uses
# these twenty for ESt 2026). G and M refuse a zero: the renderer leaves such a field out.
ElsterFormat = Literal[
    "%", "A", "B", "C", "D", "F", "G", "H", "I", "J", "K", "L", "M", "N", "P", "R", "T", "U",
    "V", "X", "Y", "Z",
]  # fmt: skip

ElsterFieldType = Literal[
    "euro_whole",  # whole euros (G, M, N, U)
    "euro_cent",  # euros and cents (P, and % where the form uses it for an amount)
    "number",  # a non-money number with decimals: an area, a percentage (%, F, R, V)
    "count",  # days, kilometres (G, U, F)
    "date",  # TT.MM.JJJJ (D)
    "period",  # TT.MM-TT.MM (B) or TT.MM.JJJJ-TT.MM.JJJJ (Z)
    "month",  # MM (K)
    "year",  # JJJJ (C)
    "text",  # free text (C)
    "code",  # a value from ELSTER's list (H, C)
    "flag",  # a check box: „X“ (X) or „1“ (J)
    "yes_no",  # 1 = ja, 2 = nein (Y)
    "idnr",  # identification number, 11 digits (I)
    "tax_number",  # ELSTER's 13-digit tax number (A)
]

# The format letters each type may carry: a mapping row whose letter does not fit its type
# was mistyped from the Jahresdokumentation.
TYPE_FORMATS: dict[str, frozenset[str]] = {
    "euro_whole": frozenset("GMNU"),
    "euro_cent": frozenset("P%"),
    "number": frozenset("%FRV"),
    "count": frozenset("GUF"),
    "date": frozenset("D"),
    "period": frozenset("BZ"),
    "month": frozenset("K"),
    "year": frozenset("C"),
    "text": frozenset("C"),
    "code": frozenset("HC"),
    "flag": frozenset("XJ"),
    "yes_no": frozenset("Y"),
    "idnr": frozenset("I"),
    "tax_number": frozenset("A"),
}

# D702: a field is a single value, one row of a block („Einz“, „Direkt“), or the block's sum.
FieldPart = Literal["value", "row", "sum"]
# A row's field (D702): what it holds within the row, such as label, amount, total (an
# invoice's whole amount beside the deductible one), issuer, date, period, or a commute
# route's kind, km and days.
ROW_FIELD = r"^[a-z][a-z_]{1,30}$"
# `once`: one per return; `per_owner`: a context that repeats per person (with ELSTER's
# Person index) or a form one per owner (Anlage N); `per_property` and `per_child`: the
# form's instances; `per_row`: a row of a block.
# per_supported_person: one household block of Anlage Unterhalt per supported person (D707)
FieldRepeat = Literal[
    "once", "per_owner", "per_property", "per_child", "per_supported_person", "per_row"
]
# A whole-euro field rounds as the draft's line does (phase 3 D60: income down, costs up);
# every other type writes the value as it is.
Rounding = Literal["down", "up", "none"]

# --- Sources (§7): where the builder takes a field's value from ---------------------------

SourceNamespace = Literal[
    "anlage_v",  # a line key of the year's Anlage V form mapping (rulesets/<year>.yaml)
    "anlage_n",  # a line key of the year's Anlage N form mapping; `{row}` = the row's number
    "v_draft",  # a path into AnlageVDraft (schemas.tax), e.g. unit_rows.label
    "n_draft",  # a path into AnlageNDraft (schemas.employment), e.g. components.dues.items
    "v_rows",  # <Anlage V line key>/<label|issuer|date|total|amount>: the line's sources as rows
    "fact",  # <return_input kind>.<field>: a stored fact's value (RETURN_INPUT_VALUES)
    "identity",  # an IdentityField (filer_identity, D692)
    "derived",  # a DerivedValue: a value a named rule gives
    "const",  # a fixed value written as is
]
# A path segment may filter a list: `items[insurance_type=liability,accident]` keeps the items
# whose field has one of the values.
SOURCE_PATTERN = re.compile(
    r"^(anlage_v|anlage_n|v_draft|n_draft|v_rows|fact|answer|identity|derived|const):(\S+)$"
)
V_ROW_FIELDS = frozenset({"label", "issuer", "date", "total", "amount"})


class IdentityField(StrEnum):
    """The identity data a return needs (D692, §6), stored encrypted in filer_identity by
    subject (owner, household, child). Never extracted by a model."""

    OWNER_IDNR = "owner.idnr"
    OWNER_BIRTH_DATE = "owner.birth_date"
    OWNER_LAST_NAME = "owner.last_name"
    OWNER_FIRST_NAME = "owner.first_name"
    OWNER_TITLE = "owner.title"
    OWNER_RELIGION = "owner.religion"  # the form's code („Religion am 31.12.“)
    OWNER_OCCUPATION = "owner.occupation"
    HOUSEHOLD_STREET = "household.street"
    HOUSEHOLD_HOUSE_NUMBER = "household.house_number"
    HOUSEHOLD_HOUSE_NUMBER_SUFFIX = "household.house_number_suffix"
    HOUSEHOLD_ADDRESS_EXTRA = "household.address_extra"
    HOUSEHOLD_POSTCODE = "household.postcode"
    HOUSEHOLD_CITY = "household.city"
    HOUSEHOLD_MARRIED_SINCE = "household.married_since"
    HOUSEHOLD_TAX_NUMBER = "household.tax_number"  # ELSTER's 13-digit form
    HOUSEHOLD_TAX_OFFICE = "household.tax_office"  # the four-digit Bundesfinanzamtsnummer
    HOUSEHOLD_IBAN = "household.iban"
    HOUSEHOLD_ACCOUNT_HOLDER = "household.account_holder"  # A, B or both
    HOUSEHOLD_PHONE = "household.phone"
    CHILD_IDNR = "child.idnr"
    CHILD_FIRST_NAME = "child.first_name"
    CHILD_LAST_NAME = "child.last_name"  # only when it differs from the parents'
    CHILD_FAMILIENKASSE = "child.familienkasse"
    CHILD_RELATION_A = "child.relation_a"  # the form's code: leiblich, Adoptiv-, Pflegekind
    CHILD_RELATION_B = "child.relation_b"
    # Phase 12 D707 (step 2c): a supported person's identifying answers (Anlage Unterhalt)
    SUPPORTED_IDNR = "supported_person.idnr"
    SUPPORTED_NAME = "supported_person.name"  # „Name, Vorname“ (line 19)
    SUPPORTED_BIRTH_DATE = "supported_person.birth_date"
    SUPPORTED_DEATH_DATE = "supported_person.death_date"
    SUPPORTED_OCCUPATION = "supported_person.occupation"  # „Beruf, Familienstand“ (line 20)
    SUPPORTED_ADDRESS = "supported_person.address"  # the household's address (line 10)
    SUPPORTED_SPOUSE_NAME = "supported_person.spouse_name"  # line 22
    SUPPORTED_CONTRIBUTORS = "supported_person.contributors"  # line 46, per year, by position


class DerivedValue(StrEnum):
    """Values the builder takes from the return's structure or from a named rule (step 2,
    rules/tax/elster/), never a figure the drafts hold computed again (§7)."""

    TAX_YEAR = "tax_year"  # the Veranlagungszeitraum
    PERSON = "person"  # ELSTER's Person index: PersonA or PersonB, the owner's place
    FORM_SEQUENCE = "form_sequence"  # the Anlage V's running number
    SENDER_NAME = "sender_name"  # „<first> <last>“ of the sending owner, cut to 45
    SENDER_STREET = "sender_street"  # street and number, cut to 30
    VERSION_COPYRIGHT = "version_copyright"  # the software's copyright line (max. 50)
    JOINT_ASSESSMENT = "joint_assessment"  # the Zusammenveranlagung box (D687)
    ACCOUNT_HOLDER_A = "account_holder_a"  # household.account_holder names A
    ACCOUNT_HOLDER_B = "account_holder_b"  # household.account_holder names B
    # Σ of the rounded amounts placed under the sum's parent context: the rows' amount (or
    # `total` where the rows carry no amount), or the block's „Direkt“ value. Every sum on
    # every form is the sum of its rounded rows (Q-O424 as answered); the draft's own figure
    # (`draft_source`) goes beside it so the preview shows the difference (ElsterValue.draft).
    ROWS_SUM = "rows_sum"
    # Σ of the placed values of the fields `adds` names, less those `subtracts` names (the
    # Anlage V's income and cost totals, ERiC rules 100700001 and 100700002; its surplus,
    # rule 3153), so a total agrees with the rounded sums it is made of.
    PLACED_TOTAL = "placed_total"
    # An owner's share of the placed surplus, in the property's ownership shares the draft
    # applies, split by largest remainder (ties to the first owner, D60), so the shares add
    # up to the surplus (ERiC rule 2619).
    PLACED_SHARE = "placed_share"
    AFA_PERCENT = "afa_percent"  # AfaLine.rate (a fraction, 0.02) as the form's percent 2.00
    # header.living_area in whole square metres, half up (68.40 → 68, 68.50 → 69)
    LIVING_AREA_WHOLE = "living_area_whole"
    REPLACEMENT_BENEFIT_LABEL = "replacement_benefit_label"  # the benefit's German name
    WORK_ROOM_LABEL = "work_room_label"  # „Häusliches Arbeitszimmer“, flat or actual
    FERRY_FLIGHT_LABEL = "ferry_flight_label"  # „Flug- und Fährkosten“
    # D705 (5): the rows of „Weitere Werbungskosten“: the telecom share first (its label
    # „Telekommunikationskosten (Arbeitsanteil)“), then the draft's other items but ferry
    OTHER_ITEM_LABEL = "other_item_label"
    OTHER_ITEM_AMOUNT = "other_item_amount"
    # D705 (8): a childcare row's period and the child's two household periods of line 70, as
    # a person answered them on the childcare rows
    CHILDCARE_PERIOD = "childcare_period"
    PARENTS_HOUSEHOLD_PERIOD = "parents_household_period"
    CHILD_HOUSEHOLD_PERIOD = "child_household_period"
    # D705 (14): church tax refunded by an assessment (Anlage SA line 4, „erstattet“)
    CHURCH_TAX_REFUNDED = "church_tax_refunded"
    # D706 (1): Anlage N line 66, the tax-free reimbursement of training costs, 0 beside the
    # training rows (phase 4b's amounts are net of it)
    TRAINING_REIMBURSED = "training_reimbursed"
    # D707: the supported person's identification number, never an owner's (rule 100120046)
    SUPPORTED_IDNR = "supported_idnr"
    # Σ over the owner's business trips (TripDetail): days of more than 8 hours, arrival and
    # departure days, days of 24 hours, the breakfast cut
    TRIP_DAY_TRIP_DAYS = "trip_day_trip_days"
    TRIP_TRAVEL_DAYS = "trip_travel_days"
    TRIP_FULL_DAYS = "trip_full_days"
    TRIP_BREAKFAST_CUT = "trip_breakfast_cut"
    PROPERTY_STREET = "property_street"  # „<street> <house number>“ of the property
    AFA_KIND = "afa_kind"  # Z33 Art: 1 linear, 2 degressiv (AfaLine.method)
    # Σ of the owner's other_insurance items of type supplementary_health
    SUPPLEMENTARY_HEALTH_SUM = "supplementary_health_sum"
    CHURCH_TAX_LABEL = "church_tax_label"  # „Kirchensteuer laut Lohnsteuerbescheinigung“
    # the church tax withheld on pay, per owner, from the confirmed certificates (D693)
    CHURCH_TAX_WITHHELD = "church_tax_withheld"
    # rules/tax/anlage_n/children.py: the Kindergeld of the year for one child
    CHILD_KINDERGELD_YEAR = "child_kindergeld_year"
    CHILD_PERIOD = "child_period"  # the child's months in the year, TT.MM-TT.MM


# --- The mapping (§7, D693, D702) -------------------------------------------------------

FIELD_ID = re.compile(r"^(E[0-9]{7}|[A-Z][A-Za-z_]{1,40})$")
CONTEXT = re.compile(r"^([A-Za-z0-9_]+(/[A-Za-z0-9_]+)*)?$")
KEY = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z0-9_]+)*$")


class ElsterField(Schema):
    """One field of one form (§7 as amended by D702). `context` is the path below the form's
    root as the Jahresdokumentation names it ("" for the root); `feldkennung` ELSTER's id;
    `line` the printed Zeile, None where the form prints none (Vorsatz, an index). No label:
    ELSTER's descriptions stay out of the public repository (D701); a screen shows the
    field sheet's own label for the key."""

    key: str = Field(pattern=KEY.pattern, max_length=80)
    form: ElsterForm
    context: str = Field(pattern=CONTEXT.pattern, max_length=120)
    feldkennung: str = Field(pattern=FIELD_ID.pattern)
    line: int | None = Field(default=None, ge=1, le=200)
    type: ElsterFieldType
    format: ElsterFormat
    max_length: int | None = Field(default=None, ge=1, le=3000)
    rounding: Rounding = "none"
    repeat: FieldRepeat
    person: Literal["A", "B"] | None = None  # a field of one person in a context of its own
    part: FieldPart = "value"
    row_field: str | None = Field(default=None, pattern=ROW_FIELD)
    edaten: bool = False  # „Markierung: eDaten“: left empty, the Finanzamt takes it (D693)
    required: bool = False  # ELSTER's Pflichtfeld within its context
    source: str = Field(pattern=SOURCE_PATTERN.pattern, max_length=160)
    # A code field whose source holds Hausbuch's value: the ELSTER code for each value.
    codes: dict[str, str] | None = None
    # A derived sum or total: the draft's own figure for the same line, shown beside the
    # placed value in the preview (Q-O424).
    draft_source: str | None = Field(default=None, pattern=SOURCE_PATTERN.pattern, max_length=160)
    # derived:rows_sum and derived:placed_total: the field ids of the same form whose placed
    # values it adds (every row's, for a row field) and, for a total, subtracts.
    adds: list[str] = Field(default_factory=list)
    subtracts: list[str] = Field(default_factory=list)
    # A row sent only together with its block's sum, which is e-Daten: when the sum is left to
    # the Finanzamt, the rows are too (ERiC rule 724 refuses rows without their sum).
    with_edaten_sum: bool = False
    # A row repeating at a context segment above its own (Anlage Unterhalt's Ek_ns_A holds Br_AL
    # and VBez): the segment its rows are numbered at; None, the context's last segment.
    row_at: str | None = Field(default=None, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        problems = []
        if self.format not in TYPE_FORMATS[self.type]:
            problems.append(f"format {self.format} does not fit type {self.type}")
        if (self.part == "row") != (self.row_field is not None):
            problems.append("a row field names its row_field, no other part does")
        if (self.part == "row") != (self.repeat == "per_row"):
            problems.append("a row repeats per_row, and only a row does")
        if self.part != "row":
            form_repeat = FORM_REPEAT[self.form]
            if form_repeat != "once" and self.repeat != form_repeat:
                problems.append(f"a field of {self.form.value} repeats {form_repeat}")
            if (
                form_repeat == "once"
                and self.repeat not in ("once", "per_owner")
                and not (self.repeat == "per_supported_person" and self.form is ElsterForm.EST1A_U)
            ):
                problems.append(f"a field of {self.form.value} repeats once or per_owner")
        if self.row_at is not None and (
            self.part != "row" or self.row_at not in self.context.split("/")
        ):
            problems.append("row_at names a segment of a row's context")
        if (self.rounding != "none") != (self.type == "euro_whole"):
            problems.append("a whole-euro field rounds down or up, no other field rounds")
        if self.codes is not None and self.type != "code":
            problems.append("only a code field translates values")
        if self.person is not None and self.repeat != "once":
            problems.append("a field of one person occurs once")
        derived_sum = self.source in (
            "derived:rows_sum",
            "derived:placed_total",
            "derived:placed_share",
        )
        if self.draft_source is not None and not derived_sum:
            problems.append("only a derived sum names the draft's figure beside it")
        adds_named = self.source in ("derived:rows_sum", "derived:placed_total")
        if adds_named != bool(self.adds):
            problems.append("a sum or a placed total names what it adds, nothing else does")
        if self.subtracts and self.source != "derived:placed_total":
            problems.append("only a placed total subtracts")
        if self.with_edaten_sum and (self.part != "row" or self.edaten):
            problems.append("a row, not itself e-Daten, goes with its e-Daten sum")
        if problems:
            raise ValueError(f"elster.field_invalid: {self.key}: {'; '.join(problems)}")
        return self

    @property
    def namespace(self) -> str:
        return self.source.partition(":")[0]

    @property
    def path(self) -> str:
        return self.source.partition(":")[2]


class ElsterFormEntry(Schema):
    """A form of the year: `mapped` (its fields are below) or `planned` (D703: not yet built;
    a year whose data need it is refused by D700's safety net)."""

    form: ElsterForm
    status: Literal["mapped", "planned"]
    max_instances: int = Field(ge=1, le=999)  # the Jahresdokumentation's „max. lfd. Nr.“
    reason: str | None = Field(default=None, min_length=1, max_length=300)

    @model_validator(mode="after")
    def _planned_says_why(self) -> Self:
        if (self.status == "planned") != (self.reason is not None):
            raise ValueError("a planned form says why, a mapped one does not")
        return self


NotSentReason = Literal[
    "edaten_elsewhere",  # the figure is transmitted data on another form's field
    "computed",  # a figure the form leaves to the Finanzamt (a total, the allowance)
    "not_on_the_form",  # the 2026 form has no such line
    "planned",  # its form or block is built later (D703)
    "draft_lacks_detail",  # the form wants more than the draft holds (a date for a year)
]


class ElsterNotSent(Schema):
    """A line key of the Anlage N or V field sheet that the XML does not carry, and why
    (fixture field_sheet_and_xml_share_keys)."""

    key: str = Field(pattern=KEY.pattern)
    sheet: Literal["anlage_n", "anlage_v"]
    reason: NotSentReason
    note: str = Field(min_length=1, max_length=300)


class PlannedQuestion(Schema):
    """A yearly question an `answer:` source names that the questionnaire does not ask yet;
    step 2 adds it to `questionnaire/<year>.yaml` and removes it here."""

    key: str = Field(pattern=KEY.pattern)
    scope: Literal["owner", "household", "property"]
    step: Literal["2", "2b"]
    note: str = Field(min_length=1, max_length=400)


class ElsterMapping(Schema):
    """The field mapping of one form year (`rules/tax/elster/<year>.yaml`, §7). The schema
    checks the file alone; rules/tax/registry.elster_mapping resolves every source against
    the year's other rule files (elster.source_unresolved)."""

    form_year: TaxYear
    datenart_version: str = Field(pattern=r"^ESt_[0-9]{4}$")
    namespace: str = Field(
        pattern=r"^http://finkonsens\.de/elster/elstererklaerung/est/e10/v[0-9]{4}$"
    )
    status: Literal["provisional", "final"]
    source_release: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$")
    read_on: date
    forms: list[ElsterFormEntry]
    fields: list[ElsterField]
    not_sent: list[ElsterNotSent] = Field(default_factory=list)
    questions_planned: list[PlannedQuestion] = Field(default_factory=list)
    # D705 (7): a benefit kind's payer reports it to ELSTER, or not
    benefit_reporting: dict[str, Literal["reported", "not_reported"]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        problems = []
        if self.datenart_version != f"ESt_{self.form_year}":
            problems.append("datenart_version names the form year")
        if not self.namespace.endswith(f"v{self.form_year}"):
            problems.append("the namespace names the form year")
        entries = {e.form: e for e in self.forms}
        if len(entries) != len(self.forms):
            problems.append("a form is listed twice")
        missing = sorted(f.value for f in FORMS_OF_THE_RETURN if f not in entries)
        if missing:
            problems.append(f"forms of the return without an entry: {', '.join(missing)}")
        not_mapped = sorted(
            f.value for f in FORMS_OF_THE_RETURN if f in entries and entries[f].status != "mapped"
        )
        if not_mapped:
            problems.append(f"forms of the return must be mapped: {', '.join(not_mapped)}")
        with_fields = {f.form for f in self.fields}
        empty = sorted(
            e.form.value for e in self.forms if e.status == "mapped" and e.form not in with_fields
        )
        if empty:
            problems.append(f"mapped forms without a field: {', '.join(empty)}")
        stray = sorted(
            f.value for f in with_fields if f not in entries or entries[f].status != "mapped"
        )
        if stray:
            problems.append(f"fields of a form that is not mapped: {', '.join(stray)}")
        seen_ids: set[tuple[str, str, str]] = set()
        seen_keys: set[tuple[str, str | None, str, str | None]] = set()
        for f in self.fields:
            place = (f.form.value, f.context, f.feldkennung)
            if place in seen_ids:
                problems.append(f"field id mapped twice: {'/'.join(place)}")
            seen_ids.add(place)
            role = (f.key, f.person, f.part, f.row_field)
            if role in seen_keys:
                problems.append(f"key mapped twice: {f.key} ({f.part} {f.row_field or ''})")
            seen_keys.add(role)
        # A sum of its rows (D702) adds the amounts of its own block: fields under the same
        # parent context, rows or the block's „Direkt“ value.
        by_place = {(f.form, f.feldkennung): f for f in self.fields}
        for f in self.fields:
            if f.source == "derived:rows_sum":
                parent = f.context.rpartition("/")[0]
                for named in f.adds:
                    r = by_place.get((f.form, named))
                    if r is not None and not (
                        r.context.startswith(parent + "/")
                        and r.context != f.context
                        and r.type in ("euro_whole", "euro_cent")
                    ):
                        problems.append(
                            f"{f.form.value} {f.feldkennung} adds {named}, not of its block"
                        )
        # A placed total adds and subtracts fields of its own form that are mapped.
        ids_of = {(f.form, f.feldkennung) for f in self.fields}
        for f in self.fields:
            for named in (*f.adds, *f.subtracts):
                if (f.form, named) not in ids_of:
                    problems.append(f"{f.form.value} {f.feldkennung} names unmapped {named}")
        # A row that goes with its e-Daten sum has that sum in its block.
        for f in self.fields:
            if f.with_edaten_sum and not any(
                s.form == f.form
                and s.key == f.key
                and s.part == "sum"
                and s.edaten
                and s.person == f.person
                for s in self.fields
            ):
                problems.append(f"{f.form.value} {f.feldkennung}: no e-Daten sum of its block")
        # An E-number is unique within its form whatever the context.
        ids_by_form: dict[str, set[str]] = {}
        for f in self.fields:
            if f.feldkennung.startswith("E"):
                ids = ids_by_form.setdefault(f.form.value, set())
                if f.feldkennung in ids:
                    problems.append(f"field id in two contexts: {f.form.value} {f.feldkennung}")
                ids.add(f.feldkennung)
        not_sent = [(n.sheet, n.key) for n in self.not_sent]
        if len(not_sent) != len(set(not_sent)):
            problems.append("a not-sent key is listed twice")
        if problems:
            raise ValueError(f"elster.mapping_invalid: {'; '.join(problems)}")
        return self

    def find(
        self,
        key: str,
        part: FieldPart = "value",
        row_field: str | None = None,
        person: Literal["A", "B"] | None = None,
    ) -> ElsterField:
        for f in self.fields:
            if (f.key, f.part, f.row_field, f.person) == (key, part, row_field, person):
                return f
        raise KeyError(key)


# --- Identity (D692): the plaintext inside filer_identity's ciphertext --------------------

# 11 digits as the Jahresdokumentation's type IDNr. A real one never starts with 0 (§139b AO);
# ELSTER's test numbers do and go only with the test mark (ERiC handbook 6.5.2); the check
# digit is code's (step 2).
IDNR = r"^[0-9]{11}$"
TAX_NUMBER = r"^[0-9]{4}0[0-9]{8}$"  # ELSTER's 13-digit form, fifth digit 0 (format A)


class OwnerIdentity(Schema):
    """One owner's identity values (subject owner). Every field optional: a missing one is a
    gap of §6, never a guess."""

    idnr: str | None = Field(default=None, pattern=IDNR)
    birth_date: date | None = None
    last_name: str | None = Field(default=None, min_length=1, max_length=25)
    first_name: str | None = Field(default=None, min_length=1, max_length=25)
    title: str | None = Field(default=None, min_length=1, max_length=25)
    religion: str | None = Field(default=None, pattern=r"^[0-9]{2}$")
    occupation: str | None = Field(default=None, min_length=1, max_length=25)


class HouseholdIdentity(Schema):
    """The joint return's household values (subject household)."""

    street: str | None = Field(default=None, min_length=1, max_length=25)
    house_number: str | None = Field(default=None, min_length=1, max_length=4)
    house_number_suffix: str | None = Field(default=None, min_length=1, max_length=6)
    address_extra: str | None = Field(default=None, min_length=1, max_length=25)
    postcode: str | None = Field(default=None, pattern=r"^[0-9]{5}$")
    city: str | None = Field(default=None, min_length=1, max_length=25)
    married_since: date | None = None
    tax_number: str | None = Field(default=None, pattern=TAX_NUMBER)
    tax_office: str | None = Field(default=None, pattern=r"^[0-9]{4}$")
    iban: str | None = Field(default=None, pattern=r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$")
    account_holder: Literal["A", "B", "AB"] | None = None
    phone: str | None = Field(default=None, min_length=1, max_length=25)


class ChildIdentity(Schema):
    """One child's values (subject child, keyed by its `child` return_input row)."""

    idnr: str | None = Field(default=None, pattern=IDNR)
    first_name: str | None = Field(default=None, min_length=1, max_length=120)
    last_name: str | None = Field(default=None, min_length=1, max_length=120)
    familienkasse: str | None = Field(default=None, min_length=1, max_length=120)
    relation_a: str | None = Field(default=None, pattern=r"^[0-9]$")
    relation_b: str | None = Field(default=None, pattern=r"^[0-9]$")


class SupportedPersonIdentity(Schema):
    """One supported person's identifying values (subject supported_person, keyed by the
    person's first `supported_person` return_input row, D707): what Anlage Unterhalt asks of the
    person and of third parties (a spouse living there, the other contributors' „Name,
    Anschrift“ by position with the fact's contributions)."""

    idnr: str | None = Field(default=None, pattern=IDNR)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    birth_date: date | None = None
    death_date: date | None = None
    occupation: str | None = Field(default=None, min_length=1, max_length=120)
    address: str | None = Field(default=None, min_length=1, max_length=200)
    spouse_name: str | None = Field(default=None, min_length=1, max_length=120)
    # per tax year (review fix 6): last year's names never name this year's contributions
    contributors: dict[int, list[str]] = Field(default_factory=dict)

    @field_validator("contributors", mode="before")
    @classmethod
    def _legacy(cls, value: object) -> object:
        # step 2c stored a list without a year: it names no year's contributions (the count
        # to-do asks again)
        return {} if isinstance(value, list) else value

    @field_validator("contributors")
    @classmethod
    def _names(cls, value: dict[int, list[str]]) -> dict[int, list[str]]:
        for year, names in value.items():
            if not 2000 <= year <= 2100 or len(names) > 6:
                raise ValueError("contributors: up to 6 names per tax year")
            if any(not 1 <= len(v.strip()) <= 200 for v in names):
                raise ValueError("a contributor's name and address has 1 to 200 characters")
        return value


IdentitySubject = Literal["owner", "household", "child", "supported_person"]
IDENTITY_MODELS: dict[str, type[Schema]] = {
    "owner": OwnerIdentity,
    "household": HouseholdIdentity,
    "child": ChildIdentity,
    "supported_person": SupportedPersonIdentity,
}


def identity_field_resolves(name: str) -> bool:
    """An IdentityField names a field of its subject's model (checked by the fixtures)."""
    subject, _, attr = name.partition(".")
    model = IDENTITY_MODELS.get(subject)
    return model is not None and attr in model.model_fields


class FilerIdentityRow(Schema):
    """A filer_identity row as the API may show it: masked values only (§12: the last three
    characters of an identification number, a tax number or an IBAN). For `supported_person`,
    per-year contributor names/addresses (D707 fix 6) live in `contributors`."""

    id: UUID
    subject: IdentitySubject
    owner_id: UUID | None = None
    child_input_id: UUID | None = None
    source: Literal["typed", "elster_stammdaten"]
    document_id: UUID | None = None
    masked: dict[str, str] = Field(default_factory=dict)
    contributors: dict[int, list[str]] = Field(default_factory=dict)
    recorded_at: datetime
    recorded_by: UUID | None = None


# --- The certificate (D690, D691) -----------------------------------------------------

HolderKind = Literal["personal_idnr", "personal_tax_number", "organisation"]


class ElsterCertificateInfo(Schema):
    """What is shown of a stored certificate: whose, until when, of which kind. Never its
    bytes, its ciphertext, its PIN."""

    owner_id: UUID
    valid_until: date
    holder_kind: HolderKind
    uploaded_at: datetime
    uploaded_by: UUID | None = None


# --- The transmission log (D695, D704) ---------------------------------------------------

TransmissionPurpose = Literal[
    "validate",
    "test_send",
    "send",
    "permission",  # SpezRechtTeilnahme (own data) or SpezRechtAntrag (the other owner's)
    "unlock",  # SpezRechtFreischaltung with the letter's code
    "permission_list",  # SpezRechtListe
    "revoke",  # SpezRechtStorno
    "fetch",  # ElsterVaStDaten
]
# started: before the call; finished: the runner's result after it; answered: a person's
# answer to an unknown outcome, asked of the tax office (D695 as amended in step 0; Mein
# ELSTER does not list returns sent by other software, review of 15 Dec 2026).
TransmissionPhase = Literal["started", "finished", "answered"]
TransmissionOutcome = Literal["ok", "rejected", "failed", "unknown", "not_arrived"]
FollowsLink = Literal["started", "unknown"]
# Purposes that go out under a certificate (and so name its owner).
SIGNED_PURPOSES = frozenset(
    {"test_send", "send", "permission", "unlock", "permission_list", "revoke", "fetch"}
)


class ElsterMessage(Schema):
    """One message of ERiC or the server: the field id and ELSTER's text, never a value
    (§8 `messages`). A hint does not stop a send (§3a)."""

    kind: Literal["error", "hint"]
    field_id: str | None = Field(default=None, pattern=FIELD_ID.pattern)
    rule_code: str | None = Field(default=None, pattern=r"^[0-9]{6,12}$")
    text: str = Field(min_length=1, max_length=2000)


class ElsterTransmission(Schema):
    """One elster_transmission row (D695): a `started` row before the call and a `finished`
    row after it, which names the started one. A started row nothing finishes, or a finished
    row of outcome `unknown`, is an unknown outcome, never retried; a person answers it once
    (`answered`, outcome `ok` = arrived or `not_arrived`). Mirrors migration 0077's checks;
    the follower's year, test mark, hash and owner are checked by the table's keys."""

    id: UUID
    tax_year: TaxYear
    purpose: TransmissionPurpose
    phase: TransmissionPhase
    follows_id: UUID | None = None
    follows_link: FollowsLink | None = None
    xml_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    outcome: TransmissionOutcome | None = None
    eric_code: int | None = None
    server_code: str | None = Field(default=None, max_length=40)
    transfer_ticket: str | None = Field(default=None, max_length=100)
    messages: list[ElsterMessage] = Field(default_factory=list)
    xml_document_id: UUID | None = None
    receipt_document_id: UUID | None = None
    answer_document_id: UUID | None = None
    eric_version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$")
    test_mark: bool
    owner_id: UUID | None = None
    recorded_at: datetime
    recorded_by: UUID | None = None
    # 0082 (§11): whose certificates a permission, unlock, revoke or fetch call is about
    data_owner_id: UUID | None = None

    @model_validator(mode="after")
    def _shape(self) -> Self:
        problems = []
        result = (
            self.eric_code,
            self.server_code,
            self.transfer_ticket,
            self.receipt_document_id,
            self.answer_document_id,
        )
        sends = ("test_send", "send")
        if self.phase == "started":
            if self.follows_id is not None or self.follows_link is not None:
                problems.append("a started row follows no row")
            if self.outcome is not None or any(v is not None for v in result):
                problems.append("a started row has no result yet")
        elif self.phase == "finished":
            if self.follows_id is None or self.follows_link != "started":
                problems.append("a finished row follows its started row")
            if self.outcome not in ("ok", "rejected", "failed", "unknown"):
                problems.append("a finished row has the runner's outcome")
            elif (self.outcome == "unknown") != (self.eric_code is None):
                problems.append("a finished row has ERiC's code unless its outcome is unknown")
            if self.outcome != "ok" and self.transfer_ticket is not None:
                problems.append("only a call that went through has a transfer ticket")
            if self.outcome == "ok" and self.purpose in sends and self.transfer_ticket is None:
                problems.append("a send that went through has its transfer ticket")
        else:
            if self.follows_id is None or self.follows_link is None:
                problems.append("an answer follows the call whose outcome is unknown")
            if self.outcome not in ("ok", "not_arrived") or self.purpose not in sends:
                problems.append("an answer says whether a send arrived")
            if self.recorded_by is None or any(v is not None for v in result):
                problems.append("an answer is a person's, without ERiC's result")
        if (self.purpose in SIGNED_PURPOSES) != (self.owner_id is not None):
            problems.append("a call under a certificate names its owner, a validation none")
        if (self.purpose in ("validate", *sends)) != (self.xml_sha256 is not None):
            problems.append("a return's call, and only a return's, names the hash of its XML")
        if self.purpose == "send" and self.test_mark:
            problems.append("a real send carries no test mark")
        if self.purpose == "test_send" and not self.test_mark:
            problems.append("a test send carries the test mark")
        if (self.purpose in ("permission", "unlock", "revoke", "fetch")) != (
            self.data_owner_id is not None
        ):
            problems.append("a Belegabruf call about an owner's data names that owner")
        if problems:
            raise ValueError("; ".join(problems))
        return self


# --- Confirmations and waivers (D694, D697, D700) ----------------------------------------

ConfirmationRole = Literal["sender", "other_owner", "waiver", "signed_copy"]
# The claims the household may give up for a year (D700, the safety net of D703).
WaiverKey = Literal["extraordinary", "riester", "maintenance", "job_move"]
# D705 (11): one draft finding given up for the year: `draft:<form>:<owner or property>:<code>`.
DRAFT_WAIVER_PATTERN = r"^draft:(N|V):[A-Za-z0-9-]{1,36}:[a-z0-9_.]{1,64}$"
DraftWaiverKey = Annotated[str, Field(pattern=DRAFT_WAIVER_PATTERN)]
AnyWaiverKey = WaiverKey | DraftWaiverKey


class ElsterConfirmation(Schema):
    id: UUID
    tax_year: TaxYear
    xml_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    role: ConfirmationRole
    waiver_key: AnyWaiverKey | None = None
    document_id: UUID | None = None
    note: str | None = Field(default=None, max_length=500)
    recorded_at: datetime
    recorded_by: UUID  # a person's act (0077)

    @model_validator(mode="after")
    def _shape(self) -> Self:
        if (self.role == "waiver") != (self.waiver_key is not None):
            raise ValueError("a waiver names its key, a confirmation none")
        if (self.role == "signed_copy") != (self.document_id is not None):
            raise ValueError("a signed copy names its document, nothing else does")
        if self.role != "waiver" and self.xml_sha256 is None:
            raise ValueError("a confirmation names the hash of the XML it confirms")
        return self


# --- The check before sending (§9, D697) -----------------------------------------------

BlockerCode = Literal[
    # income the app cannot declare (never waivable)
    "elster.crypto_disposal",
    "elster.crypto_rewards",
    "elster.capital_untaxed",
    "elster.property_sold",
    "elster.other_income",
    # figures that are not final
    "elster.pay_projected",
    "elster.mapping_provisional",
    "elster.rule_provisional",
    "elster.questions_open",
    "elster.gap",
    "elster.validation_failed",
    "elster.private_insurance",
    # D705 (1): a non-zero draft line the return does not carry
    "elster.line_not_placed",
    # D705 (11): a draft warning, a provisional line or an estimate (waivable one by one)
    "elster.draft_warning",
    # D700 / D703: a form or line not built yet (waivable)
    "elster.form_planned",
    # state
    "elster.already_sent",
    "elster.outcome_unknown",
    "elster.live_off",
    "elster.library_beta",
    "elster.certificate_missing_or_expired",
    "elster.notices_unseen",
    "elster.other_owner_unconfirmed",
    "elster.before_year_end",  # §3a: ERiC refuses a year before it has ended
]
# What the send service refuses besides the blockers (§10, D694, D695 as amended).
SendRefusal = Literal[
    "elster.preview_stale",  # the XML's hash is not the previewed and confirmed one
    "elster.call_in_flight",  # another call to ELSTER runs for the workspace (the lock)
    "elster.nothing_to_answer",  # no unknown outcome is open, or it was answered already
    "elster.certificate_unreadable",  # the stored certificate does not open for this owner
    "elster.pin_wrong",  # ERiC's PIN check before the started row (review, 15 Dec 2026)
    "elster.pin_locked",
    "elster.call_may_still_run",  # a bare started row younger than the call's time limit
    "elster.test_case_unavailable",  # no documented test case (offices.py) for a test send
    "elster.memory_dir_missing",  # /dev/shm not writable: the certificate is never on disk
]
WarningCode = Literal[
    "elster.deduction_proposals_open",
    "elster.beleg_differs_kept",
    "elster.refund_changed",
    "elster.hint",  # an ERiC hint (§3a)
]
# Blockers a real send has but a test send does not (§9, fixture
# mapping_provisional_blocks_real_not_test).
REAL_ONLY_BLOCKERS: frozenset[str] = frozenset(
    {
        "elster.mapping_provisional",
        "elster.rule_provisional",
        "elster.live_off",
        "elster.library_beta",
        "elster.other_owner_unconfirmed",
        "elster.already_sent",
    }
)


class ElsterIssue(Schema):
    """A blocker or a warning with its to-do (§9). `waiver_key` names the claim a person may
    give up instead (D700); `refs` the stored rows it is about."""

    code: BlockerCode | WarningCode
    severity: Literal["blocker", "warning"]
    waiver_key: AnyWaiverKey | None = None
    params: dict[str, str] = Field(default_factory=dict)
    refs: list[UUID] = Field(default_factory=list)

    @model_validator(mode="after")
    def _severity(self) -> Self:
        blocker = self.code in get_args(BlockerCode)
        if blocker != (self.severity == "blocker"):
            raise ValueError("a blocker code is a blocker, a warning code a warning")
        if self.waiver_key is not None:
            draft = self.waiver_key.startswith("draft:")
            if self.code != ("elster.draft_warning" if draft else "elster.form_planned"):
                raise ValueError("only a planned form's claim or a draft finding can be waived")
        return self


# --- What the renderer places (§7, fixtures elster_xml.yaml) -----------------------------

ElsterSourceKind = SourceKind | Literal["filer_identity", "elster_mapping", "owner"]
_FILE_KINDS = frozenset({"rule", "tariff", "anlage_n_rule_set", "elster_mapping"})


class ElsterSourceRef(Schema):
    """What a placed value came from (principle 2): a stored record, or the mapping file for a
    constant (no id)."""

    kind: ElsterSourceKind
    id: UUID | None = None

    @model_validator(mode="after")
    def _id(self) -> Self:
        if (self.id is None) != (self.kind in _FILE_KINDS):
            raise ValueError("every source but a rule file names its record")
        return self


# Decimals as decimal strings, dates ISO, counts as digits: the field's type says how the
# renderer writes it (German notation, §3a). A check box or yes/no is a bool.
ElsterScalar = bool | str


class ElsterValue(Schema):
    """One value the builder places (step 2) and the renderer writes: the mapping field it
    goes to (key, part, row_field), which occurrence (owner A/B, the n-th property or child,
    the n-th row of the block), the value as the draft holds it, and its sources."""

    key: str = Field(pattern=KEY.pattern)
    part: FieldPart = "value"
    row_field: str | None = Field(default=None, pattern=ROW_FIELD)
    person: Literal["A", "B"] | None = None
    instance: int | None = Field(default=None, ge=1, le=999)  # property or child number
    row: int | None = Field(default=None, ge=1, le=99)
    value: ElsterScalar
    sources: list[ElsterSourceRef] = Field(min_length=1)
    # D693: an e-Daten field is sent only when a person kept a differing value (§11) or has
    # no e-Daten for it; rows `with_edaten_sum` follow their sum
    send_edaten: bool = False
    # A derived sum or total: the draft's own figure for the line (`draft_source`), so the
    # preview shows where the rounded rows differ from it (Q-O424). Never sent.
    draft: Money | None = None


class ElsterHeader(Schema):
    """The transfer header's parts that vary (§3): the test mark, the receiving tax office,
    the Hersteller-ID (a placeholder in every fixture, D701)."""

    test: bool
    hersteller_id: str = Field(pattern=r"^(\{HERSTELLER_ID\}|[0-9]{5})$")
    tax_office: str = Field(pattern=r"^[0-9]{4}$")
    state: str = Field(pattern=r"^[A-Z]{2}$")
    data_supplier: str = Field(min_length=1, max_length=45)


class ElsterReturnValues(Schema):
    """The renderer's whole input: the year, the header and every placed value."""

    tax_year: TaxYear
    header: ElsterHeader
    values: list[ElsterValue]


# --- Events (§8; ids, codes and hashes only) --------------------------------------------


class ElsterCertificateChanged(Schema):
    """elster.certificate_stored and elster.certificate_removed (entity = the
    elster_certificate row)."""

    owner_id: UUID
    valid_until: date | None = None
    holder_kind: HolderKind | None = None


class ElsterTransmitted(Schema):
    """elster.validated, .test_sent, .sent, .send_unknown, .permission_requested,
    .permission_unlocked, .belege_fetched (entity = the finished elster_transmission row, or
    the started one for send_unknown). Never a value, a PIN or a message text."""

    tax_year: int
    purpose: TransmissionPurpose
    outcome: TransmissionOutcome
    xml_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    eric_code: int | None = None
    test_mark: bool
    owner_id: UUID | None = None
    documents: int = Field(default=0, ge=0)  # a fetch: how many certificates came


class ElsterConfirmed(Schema):
    """elster.confirmed and elster.waived (entity = the elster_confirmation row)."""

    tax_year: int
    role: ConfirmationRole
    xml_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    waiver_key: AnyWaiverKey | None = None
    document_id: UUID | None = None


ElsterNotice = Literal["data_protection", "os_data", "log_files"]


class ElsterNoticesSeen(Schema):
    """workspace.elster_notices_seen (D699): the member who confirmed having seen them."""

    notices: list[ElsterNotice] = Field(min_length=1)
    seen_by: UUID


class ElsterLiveChanged(Schema):
    """workspace.elster_live_changed (D689): the switch „Echte Abgabe erlauben“."""

    enabled: bool


class ElsterSenderChanged(Schema):
    """workspace.elster_sender_changed (Q-O433 (a), migration 0081): Person A, the owner who
    sends; None: back to the default (the owner whose certificate is stored)."""

    owner_id: UUID | None = None


class ElsterIdentityRecorded(Schema):
    """elster.identity_recorded (D692; entity = the new filer_identity row): which subject,
    whose, typed or fetched, and the row it supersedes. Never a value."""

    subject: IdentitySubject
    subject_id: UUID | None = None
    source: Literal["typed", "elster_stammdaten"]
    supersedes_id: UUID | None = None


# --- What the builder reads (step 2, §15; rules/tax/elster/builder.py) -------------------


class OwnerFiling(Schema):
    """One owner as the return sees them: the place (A is the sender's place unless the
    household says otherwise), the identity typed or confirmed (filer_identity, D692; None
    while nothing is stored), and the owner's Anlage N draft (None: no pay, D195)."""

    owner_id: UUID
    person: Literal["A", "B"]
    identity_id: UUID | None = None
    identity: OwnerIdentity = OwnerIdentity()
    # D705 (6): where the pay comes from; only declared_none („Kein Arbeitslohn“) leaves the
    # Anlage N out without a word, none (nothing known) is a gap
    pay: Literal["certificate", "payslip", "expected", "declared_none", "none"]
    anlage_n: AnlageNDraft | None = None


class VRowDetail(Schema):
    """One row of an Anlage V block (D702) as the stored records give it: what the row is
    (the payee, the lender, the invoice's subject), who issued it, on which day, the whole
    invoice and the deductible amount. The service reads them from the line's sources; the
    builder never makes one up. A line whose rows do not add up to it goes out as one row."""

    label: str = Field(min_length=1, max_length=999)
    issuer: str | None = Field(default=None, min_length=1, max_length=200)
    dated: date | None = None  # the invoice's date (row_field `date`)
    total: Money | None = None
    amount: Money
    sources: list[SourceRef] = Field(min_length=1)


AnswerValue = Literal["yes", "no"]


class FilingAnswer(Schema):
    """A yearly question's answer for the return (questionnaire_answer), or the app's own
    proposal not yet confirmed (`confirmed` false, no row): an unconfirmed proposal is an open
    question (elster.questions_open)."""

    key: str = Field(pattern=KEY.pattern)
    value: AnswerValue | None = None
    answer_id: UUID | None = None
    confirmed: bool = False

    @model_validator(mode="after")
    def _confirmed_has_a_row(self) -> Self:
        if self.confirmed and (self.answer_id is None or self.value is None):
            raise ValueError("a confirmed answer is a stored row with its value")
        return self


class PropertyFiling(Schema):
    """One property's Anlage V: phase 3's draft, the rows of its blocks by line key
    (`v_rows:`), its yearly answers (holiday flat, short-term letting) and whether a tenant
    is related (Z10, from the tenancies)."""

    property_id: UUID
    draft: AnlageVDraft
    rows: dict[str, list[VRowDetail]] = Field(default_factory=dict)
    answers: list[FilingAnswer] = Field(default_factory=list)


class ChildFiling(Schema):
    """One child (return_input kind child): its first row's id (filer_identity's key), the
    identity, and what code computed for the year (Kindergeld, the months)."""

    child_input_id: UUID
    identity_id: UUID | None = None
    identity: ChildIdentity = ChildIdentity()
    kindergeld_year: Money | None = None
    period_from: date
    period_to: date


class SupportedPersonFiling(Schema):
    """One supported person (D707): the first row of the person's chain (through corrections
    and the years it was carried; the payments name it and the identity is keyed by it), and
    the identity."""

    person_input_id: UUID
    # the year's current supported_person row; None: the first row itself
    input_id: UUID | None = None
    identity_id: UUID | None = None
    identity: SupportedPersonIdentity = SupportedPersonIdentity()

    @property
    def year_input_id(self) -> UUID:
        return self.input_id or self.person_input_id


class MeansProposal(Schema):
    """The Opfergrenze's tax lines as code reads them from the year's confirmed booked
    Finanzamt lines (D707 (6'), Q-O439 (a)): a proposal a person confirms, never placed."""

    tax_paid: NonNegativeMoney
    tax_refunded: NonNegativeMoney
    allocation_ids: list[UUID] = Field(default_factory=list)


class HouseholdFiling(Schema):
    identity_id: UUID | None = None
    identity: HouseholdIdentity = HouseholdIdentity()
    # the federal state (Empfaenger/Ziel); None: no tax office of a known state, no XML
    state: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    joint: bool = True  # Zusammenveranlagung (D687)


class KeptEdaten(Schema):
    """§11, D693: a person kept the app's value against a fetched certificate that says
    otherwise („Meinen Wert behalten“), so the return sends the person's value in these
    e-Daten fields (`key`, the mapping's) for that owner instead of leaving them to the tax
    office."""

    person: Literal["A", "B"]
    key: str = Field(pattern=KEY.pattern)


class ElsterBuildInputs(Schema):
    """Everything the builder places, read once by services.elster_build: the drafts phase 3
    and 4b compute, the facts (return_input rows of the year), the identities, the answers.
    The builder does no I/O and computes no euro figure; it places, rounds by the field's rule
    and adds rounded rows (Q-O424)."""

    tax_year: TaxYear
    test: bool = True
    hersteller_id: str = Field(pattern=r"^(\{HERSTELLER_ID\}|[0-9]{5})$")
    copyright: str = Field(min_length=1, max_length=50)
    household: HouseholdFiling
    owners: list[OwnerFiling] = Field(min_length=1, max_length=2)
    properties: list[PropertyFiling] = Field(default_factory=list)
    children: list[ChildFiling] = Field(default_factory=list)
    supported_persons: list[SupportedPersonFiling] = Field(default_factory=list, max_length=99)
    means_proposal: MeansProposal | None = None  # D707 (6'): None, no booked line
    facts: list[ReturnInputFact] = Field(default_factory=list)
    answers: list[FilingAnswer] = Field(default_factory=list)  # household and owner questions
    # §11 (step 4): the e-Daten fields a kept difference to a fetched certificate sends
    kept_edaten: list[KeptEdaten] = Field(default_factory=list)

    @model_validator(mode="after")
    def _places(self) -> Self:
        persons = [o.person for o in self.owners]
        if len(set(persons)) != len(persons) or "A" not in persons:
            raise ValueError("the owners take the places A and B, A first")
        return self


class ElsterBuild(Schema):
    """What the builder returns: the placed values (the renderer's input) and every gap as a
    to-do (elster.gap with the field, elster.questions_open with the question). `values` is
    None while the transfer header cannot be formed (no tax office or federal state)."""

    values: ElsterReturnValues | None
    issues: list[ElsterIssue] = Field(default_factory=list)


# --- The check before sending (§9, rules/tax/elster/blockers.py, elster_blockers.yaml) ----


class HeldDisposal(Schema):
    """A coin or a property: the day it was bought (a property: the purchase contract) and the
    day it was sold, swapped or spent (a property: the sale contract)."""

    bought_on: date
    sold_on: date


class CapitalIncome(Schema):
    """A distribution, sale or interest on a depot or an exchange in the year, and whether
    capital-income tax was booked for that account in the year."""

    kind: Literal["distribution", "sale", "interest"]
    account_id: UUID | None = None
    tax_withheld: bool


class DraftFinding(Schema):
    """D705 (11): what in a draft is not final enough to send: a warning of severity
    `warning` (its code and params, the to-do's text), a `provisional` line (its key) or an
    Anlage N of status `estimate` (code `anlage_n.estimate`). `subject` is the owner's letter
    or the property's id; with the form and code it is the waiver's key."""

    form: Literal["N", "V"]
    subject: str = Field(pattern=r"^[A-Za-z0-9-]{1,36}$")
    kind: Literal["warning", "provisional_line", "estimate"]
    code: str = Field(pattern=r"^[a-z0-9_.]{1,64}$")
    params: dict[str, str] = Field(default_factory=dict)

    @property
    def waiver_key(self) -> str:
        return f"draft:{self.form}:{self.subject}:{self.code}"


Person = Literal["A", "B"]
AnswerYesNo = Literal["yes", "no", "not_applicable"]


class ElsterCheckInputs(Schema):
    """What the check before sending reads (§9), as the service gathers it once: the year's
    facts as the blocking rules need them, the builder's gaps and the send state. D705 (12):
    nothing the service must gather has a default, so an input left out is an error, not a
    clean year."""

    tax_year: TaxYear
    today: date
    purpose: Literal["send", "test_send"]
    # D705 (6): declared_none is „Kein Arbeitslohn“ (D195); none is no pay source at all (a gap)
    pay: dict[Person, Literal["certificate", "payslip", "expected", "declared_none", "none"]]
    crypto_disposals: list[HeldDisposal]
    crypto_rewards: list[date]  # staking, lending, airdrops
    capital: list[CapitalIncome]
    properties_sold: list[HeldDisposal]
    # confirmed answers by key, the household's and the properties' (a property question:
    # „yes“ for any property counts)
    answers: dict[str, AnswerYesNo]
    # each owner's confirmed answers by key (D705 (12))
    owner_answers: dict[Person, dict[str, AnswerYesNo]]
    # unanswered, or only proposed by the app and not confirmed
    open_questions: list[str]
    waivers: list[AnyWaiverKey]
    # per owner: an other_expense row of class job_move is recorded for the year (D703)
    job_move_recorded: dict[Person, bool]
    # D707 (7'): the supported persons typed for the year (Anlage Unterhalt is built)
    supported_persons: int = Field(ge=0)
    mapping_status: Literal["provisional", "final"]
    rule_files_provisional: bool
    insurance: dict[Person, Literal["statutory", "private"]]
    draft_findings: list[DraftFinding]  # D705 (11): blockers.draft_findings
    deduction_proposals_open: int = Field(ge=0)
    beleg_differs_kept: bool
    refund_changed: bool
    # §11 (step 4): the pension certificates fetched for the year (a Riester certificate that
    # intends a deduction turns household.riester into its blocker even without a „yes“)
    pension_certificates: list[Literal["riester", "ruerup"]] = Field(default_factory=list)
    build_issues: list[ElsterIssue]  # the builder's to-dos
    live: bool
    library_beta: bool
    certificate_valid: bool
    notices_seen: bool
    other_owner_confirmed: bool
    already_sent: bool
    outcome_unknown: bool


# --- The API of step 3 (§12): what the routes take and give --------------------------------
# No model here carries the certificate, a PIN (only the send's body, as a SecretStr), the
# Hersteller-ID or an unmasked identification number, tax number or IBAN.

SHA256_HEX = r"^[0-9a-f]{64}$"
YearSendStatus = Literal["filed", "outcome_unknown", "not_filed"]


class ElsterFormYear(Schema):
    tax_year: TaxYear
    status: Literal["provisional", "final"]


class ElsterCertificateState(ElsterCertificateInfo):
    """A stored certificate as Einstellungen › ELSTER shows it; `readable` false after a
    rotation of the session key (upload it again, §4)."""

    readable: bool
    expired: bool


class ElsterIdentitySubject(Schema):
    """One child or supported person that can hold a filer_identity row, keyed by its
    return_input chain root (`subject_id`, matching `elster_build`)."""

    subject_id: UUID
    label: str = ""
    tax_year: TaxYear | None = None
    contributions_by_year: dict[int, int] = Field(default_factory=dict)


class ElsterStatus(Schema):
    """GET /elster/status (§12)."""

    available: bool  # ERiC is installed on this machine
    eric_version: str | None = None
    library_beta: bool
    form_years: list[ElsterFormYear]
    certificates: list[ElsterCertificateState]
    sender_owner_id: UUID | None = None  # the stored choice (Q-O433 (a)); None: the default
    person_a: UUID | None = None  # who sends now: the choice, or the default
    notices_seen: list[ElsterNotice]  # by the member asking
    notices: list[ElsterNotice]  # every notice to see before first use (D699)
    live: bool
    test_send_offered: bool  # §10: while `elster_live` is off (and in Einstellungen)
    call_in_flight: bool
    children: list[ElsterIdentitySubject] = Field(default_factory=list)
    supported_persons: list[ElsterIdentitySubject] = Field(default_factory=list)


class ElsterLivePut(Schema):
    enabled: bool


class ElsterSenderPut(Schema):
    owner_id: UUID | None = None


class ElsterNoticesBody(Schema):
    notices: list[ElsterNotice] = Field(min_length=1)


class ElsterIdentityPut(Schema):
    """PUT /elster/identity/{subject}: the subject's values, written whole (a new row that
    supersedes the current one). `subject_id`: the owner, or the child's or supported person's
    return_input row (resolved to its chain root); none for the household. `contributors`: for
    `supported_person` only, merged per tax year so editing one year keeps the others (D707)."""

    subject_id: UUID | None = None
    values: dict[str, str | None]
    contributors: dict[int, list[str]] | None = None


class ElsterPreviewField(Schema):
    """One field that will be sent (§10 (2)): where it goes on the form, its value as sent
    (an identification number, a tax number or an IBAN masked to its last three characters)
    and what it came from („Woher?“)."""

    form: ElsterForm
    line: int | None = None
    feldkennung: str
    key: str
    part: FieldPart = "value"
    row_field: str | None = None
    person: Literal["A", "B"] | None = None
    instance: int | None = None
    row: int | None = None
    value: ElsterScalar
    edaten: bool = False  # the tax office takes it from the reported data (D693)
    send_edaten: bool = False
    sources: list[ElsterSourceRef]


class ElsterValidation(Schema):
    """The newest validation of the current XML: ERiC's outcome and messages, and whether its
    preview PDF is kept."""

    transmission_id: UUID
    outcome: TransmissionOutcome
    eric_code: int | None = None
    messages: list[ElsterMessage] = Field(default_factory=list)
    preview_pdf: bool
    recorded_at: datetime


class ElsterReturnView(Schema):
    """GET /tax/{year}/elster/return (§12): the fields by form with their sources, the
    blockers and warnings of a real send, the hash, the confirmations since the last send
    began, and the year's state."""

    tax_year: TaxYear
    status: YearSendStatus
    xml_sha256: str | None = Field(default=None, pattern=SHA256_HEX)
    person_a: UUID | None = None
    fields: list[ElsterPreviewField]
    blockers: list[ElsterIssue]
    warnings: list[ElsterIssue]
    test_blockers: list[ElsterIssue]  # what stops a test send
    confirmations: list[ElsterConfirmation]
    sender_confirmed: bool
    other_owner_confirmed: bool
    validation: ElsterValidation | None = None
    filed: ElsterTransmission | None = None  # the send that went through (or was answered so)
    unknown: ElsterTransmission | None = None  # the row an answer would follow
    # its to-do: ask the tax office (by name) whether the return arrived that day; Mein
    # ELSTER does not list returns sent by other software (review of 15 Dec 2026)
    unknown_todo: str | None = None
    call_in_flight: bool
    test_send_offered: bool
    # Ordered 1..N to match builder.py `instance` indexes for this tax year, keyed by chain root.
    child_ids: list[UUID] = Field(default_factory=list)
    supported_person_ids: list[UUID] = Field(default_factory=list)
    # §10 (3), Q-O416, frame 43: uploaded signed Freizeichnungsdokument scan for the filed send.
    signed_copy_document_id: UUID | None = None


class ElsterConfirmBody(Schema):
    xml_sha256: str = Field(pattern=SHA256_HEX)
    role: Literal["sender", "other_owner"]
    note: str | None = Field(default=None, max_length=500)


class ElsterWaiveBody(Schema):
    key: AnyWaiverKey


class ElsterResolveBody(Schema):
    arrived: bool


class ElsterSendResult(Schema):
    """What one send did: its finished row's outcome (unknown: the return view's
    `unknown_todo`, asking the tax office, §10 (5))."""

    transmission_id: UUID  # the finished row
    outcome: TransmissionOutcome
    test_mark: bool
    eric_code: int | None = None
    transfer_ticket: str | None = None
    messages: list[ElsterMessage] = Field(default_factory=list)
    xml_document_id: UUID | None = None
    receipt_document_id: UUID | None = None
    answer_document_id: UUID | None = None


class ElsterSendBody(Schema):
    """POST /tax/{year}/elster/send (§10 (4)): the hash of the previewed XML, the
    certificate's PIN for this one call (never stored, logged or echoed, D691) and whether
    it is a test send."""

    xml_sha256: str = Field(pattern=SHA256_HEX)
    pin: SecretStr
    test: bool  # required: a real send is never the default (review, 15 Dec 2026)

    @field_validator("pin")
    @classmethod
    def _pin(cls, value: SecretStr) -> SecretStr:
        if not 1 <= len(value.get_secret_value()) <= 128:
            raise ValueError("the PIN has 1 to 128 characters")
        return value
