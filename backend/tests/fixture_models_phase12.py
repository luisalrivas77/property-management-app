"""Shapes of the phase 12 YAML fixtures (docs/phases/phase-12.md §14).

Loading a fixture through these models is itself a test (tests/test_fixtures_valid.py). Every
identity in them is invented (owner A and B, child C, invented identification and tax
numbers that only have the right shape); the Hersteller-ID is the placeholder
`{HERSTELLER_ID}` the test replaces (D701). The fixtures are the contract the code of steps 1
to 5 has to meet.

The runners: tests/rules/test_phase12_elster_mapping.py (the mapping, step 0). The XML, the
check before sending, the certificates fetched and the send state are steps 2 to 4's; until
then only their shape and their references into the 2026 mapping are checked here.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import Field, model_validator

from hausbuch.schemas.common import NonNegativeMoney, Schema
from hausbuch.schemas.elster import (
    REAL_ONLY_BLOCKERS,
    BlockerCode,
    ElsterForm,
    ElsterHeader,
    SendRefusal,
    WaiverKey,
    WarningCode,
)

FIXTURES = Path(__file__).parent / "fixtures" / "phase12"


def raw(name: str) -> Any:
    return yaml.safe_load((FIXTURES / f"{name}.yaml").read_text(encoding="utf-8"))


# --- elster_mapping.yaml --------------------------------------------------------------


class FieldRef(Schema):
    key: str
    part: Literal["value", "row", "sum"] = "value"
    row_field: str | None = None
    person: Literal["A", "B"] | None = None


class SetChange(FieldRef):
    field: Literal[
        "source", "feldkennung", "format", "type", "context", "repeat", "draft_source", "adds"
    ]
    value: str  # for `adds`, field ids separated by commas


class MappingChange(Schema):
    set: SetChange | None = None
    copy_: FieldRef | None = Field(default=None, alias="copy")
    drop_form: ElsterForm | None = None
    drop_rows_of: str | None = None

    @model_validator(mode="after")
    def _one(self) -> MappingChange:
        given = [v for v in (self.set, self.copy_, self.drop_form, self.drop_rows_of) if v]
        if len(given) != 1:
            raise ValueError("a change does exactly one thing")
        return self


class MappingCase(Schema):
    name: str
    year: int | None = None
    change: MappingChange | None = None
    error: str | None = None
    fields_at_least: int | None = None
    mapped: list[ElsterForm] = Field(default_factory=list)
    planned: list[ElsterForm] = Field(default_factory=list)
    status: Literal["provisional", "final"] | None = None
    source_release: str | None = None
    sheets_covered: list[Literal["anlage_n", "anlage_v"]] = Field(default_factory=list)
    edaten: list[str] = Field(default_factory=list)
    not_edaten: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shape(self) -> MappingCase:
        if (self.year is None) == (self.change is None):
            raise ValueError("a case loads a year's file or changes the 2026 file")
        return self


class MappingFixture(Schema):
    cases: list[MappingCase]


# --- elster_xml.yaml ------------------------------------------------------------------


class XmlValue(Schema):
    """One placed value (schemas.elster.ElsterValue with `src` labels for its sources)."""

    key: str
    part: Literal["value", "row", "sum"] = "value"
    row_field: str | None = None
    person: Literal["A", "B"] | None = None
    instance: int | None = Field(default=None, ge=1)
    row: int | None = Field(default=None, ge=1)
    value: bool | str
    src: str | list[str] | None = None
    send_edaten: bool = False
    draft: str | None = None  # the draft's own figure beside a derived sum (Q-O424)

    @model_validator(mode="after")
    def _row(self) -> XmlValue:
        if (self.part == "row") != (self.row is not None):
            raise ValueError("a row value names its row, no other value does")
        return self


class XmlDrop(Schema):
    key: str | None = None
    person: Literal["A", "B"] | None = None
    row: int | None = None
    form: ElsterForm | None = None


class XmlHeaderChange(Schema):
    test: bool | None = None


class XmlExpect(Schema):
    present: dict[str, str] = Field(default_factory=dict)
    absent: list[str] = Field(default_factory=list)
    count: dict[str, int] = Field(default_factory=dict)


class XmlCase(Schema):
    name: str
    header: ElsterHeader | XmlHeaderChange | None = None
    values: list[XmlValue] | None = None
    golden: str | None = None
    base: str | None = None
    drop: list[XmlDrop] = Field(default_factory=list)
    add: list[XmlValue] = Field(default_factory=list)
    expect: XmlExpect | None = None
    error: str | None = None

    @model_validator(mode="after")
    def _shape(self) -> XmlCase:
        if (self.base is None) == (self.values is None):
            raise ValueError("a case has its own values or derives from a base")
        if self.values is not None and not isinstance(self.header, ElsterHeader):
            raise ValueError("a case with its own values has the whole header")
        if self.values is not None and self.golden is None:
            raise ValueError("a case with its own values names its golden file")
        if self.base is not None and (self.expect is None) == (self.error is None):
            raise ValueError("a derived case states an expectation or an error")
        unsourced = [v.key for v in (self.values or []) + self.add if not v.src]
        if unsourced and self.error != "elster.value_without_source":
            raise ValueError(f"values without a source: {unsourced}")
        return self


class Conversion(Schema):
    """One named conversion of rules/tax/elster/convert.py, input to output."""

    name: Literal["afa_percent", "living_area_whole", "rows_sum", "placed_shares"]
    input: list[str] = Field(min_length=1)
    output: list[str] = Field(min_length=1)
    rounding: Literal["down", "up"] | None = None
    shares: list[str] = Field(default_factory=list)  # fractions, "1/2"

    @model_validator(mode="after")
    def _shape(self) -> Conversion:
        if (self.name == "rows_sum") != (self.rounding is not None):
            raise ValueError("a sum of rows names its rows' rounding, nothing else does")
        if (self.name == "placed_shares") != bool(self.shares):
            raise ValueError("a split names the shares, nothing else does")
        return self


class XmlFixture(Schema):
    model_config = {"extra": "ignore", "frozen": True}  # the YAML anchors base_values/header

    cases: list[XmlCase]
    conversions: list[Conversion] = Field(min_length=1)

    @model_validator(mode="after")
    def _bases(self) -> XmlFixture:
        names = {c.name: c for c in self.cases}
        for case in self.cases:
            if case.base is not None and names.get(case.base, case).values is None:
                raise ValueError(f"{case.name}: its base {case.base} has no values")
            if case.golden is not None and not (FIXTURES / "golden" / case.golden).is_file():
                raise ValueError(f"{case.name}: golden/{case.golden} is missing")
        return self


# --- elster_builder.yaml (step 2) ------------------------------------------------------


class BuilderValue(Schema):
    """A placed value a case expects present or absent; a field left out is not compared."""

    key: str
    part: Literal["value", "row", "sum"] | None = None
    row_field: str | None = None
    person: Literal["A", "B"] | None = None
    instance: int | None = Field(default=None, ge=1)
    row: int | None = Field(default=None, ge=1)
    value: bool | str | None = None
    draft: str | None = None
    send_edaten: bool | None = None  # D705 (7)


class BuilderIssue(Schema):
    code: str
    params: dict[str, str] = Field(default_factory=dict)


class FixtureFinding(Schema):
    """D705 (11): a draft's warning, provisional line or estimate status that blocks."""

    form: Literal["N", "V"]
    subject: str  # the owner's letter, or the property's id
    kind: Literal["warning", "provisional_line", "estimate"]
    code: str  # the warning's code, the line's key, or anlage_n.estimate


class BuilderCase(Schema):
    name: str
    household: str
    set: dict[str, Any] = Field(default_factory=dict)
    append: dict[str, list[Any]] = Field(default_factory=dict)
    values_of: str | None = None  # an elster_xml.yaml case
    golden: str | None = None
    present: list[BuilderValue] = Field(default_factory=list)
    absent: list[BuilderValue] = Field(default_factory=list)
    issues: list[BuilderIssue] | None = None
    # D705 (11): what blockers.draft_findings reads from the same inputs, exactly
    findings: list[FixtureFinding] | None = None

    @model_validator(mode="after")
    def _states_something(self) -> BuilderCase:
        if not (self.values_of or self.golden or self.present or self.absent) and (
            self.issues is None and self.findings is None
        ):
            raise ValueError("a case states what the builder must return")
        if self.golden is not None and not (FIXTURES / "golden" / self.golden).is_file():
            raise ValueError(f"{self.name}: golden/{self.golden} is missing")
        return self


class BuilderFixture(Schema):
    cases: list[BuilderCase]

    @model_validator(mode="after")
    def _known(self) -> BuilderFixture:
        from hausbuch.elster import households

        xml_cases = {c["name"] for c in raw("elster_xml")["cases"]}
        for case in self.cases:
            if case.household not in households.names():
                raise ValueError(f"{case.name}: no household {case.household}")
            if case.values_of is not None and case.values_of not in xml_cases:
                raise ValueError(f"{case.name}: no elster_xml case {case.values_of}")
        return self


# --- elster_blockers.yaml -------------------------------------------------------------


class Disposal(Schema):
    bought_on: date
    sold_on: date


class Reward(Schema):
    kind: Literal["staking", "lending", "airdrop"]
    booked_on: date


class CapitalEvent(Schema):
    kind: Literal["distribution", "sale", "interest"]
    account: str
    tax_withheld: bool


class BlockerYear(Schema):
    """A 2026 year; every default is the clean year of clean_year_no_blockers."""

    today: date = date(2027, 3, 1)
    # D705 (6): declared_none is „Kein Arbeitslohn“; none is no pay source known (a gap)
    pay: dict[
        Literal["A", "B"],
        Literal["certificate", "payslip", "expected", "declared_none", "none"],
    ] = Field(default_factory=lambda: {"A": "certificate", "B": "certificate"})
    crypto_disposals: list[Disposal] = Field(default_factory=list)
    crypto_rewards: list[Reward] = Field(default_factory=list)
    capital: list[CapitalEvent] = Field(default_factory=list)
    properties_sold: list[Disposal] = Field(default_factory=list)
    answers: dict[str, Literal["yes", "no"]] = Field(default_factory=dict)  # the household's
    # D705 (12): each owner's own answers, and whether a removal's costs are recorded for them
    owner_answers: dict[Literal["A", "B"], dict[str, Literal["yes", "no"]]] = Field(
        default_factory=dict
    )
    job_move_recorded: dict[Literal["A", "B"], bool] = Field(default_factory=dict)
    # D707 (7'): the supported persons typed for the year (Anlage Unterhalt, step 2c)
    supported_persons: int = Field(default=0, ge=0)
    draft_findings: list[FixtureFinding] = Field(default_factory=list)
    unanswered: list[str] = Field(default_factory=list)
    # proposed by the app (property.holiday_flat „Nein“ for long-term leases), not confirmed
    proposed_unconfirmed: list[str] = Field(default_factory=list)
    # a claim's key (D700) or one draft finding's `draft:<form>:<subject>:<code>` (D705 (11))
    waivers: list[str] = Field(default_factory=list)
    mapping_status: Literal["provisional", "final"] = "final"
    rule_files_provisional: bool = False
    deduction_proposals_open: int = Field(default=0, ge=0)
    prepayments: NonNegativeMoney = Decimal("0")
    insurance: dict[Literal["A", "B"], Literal["statutory", "private"]] = Field(
        default_factory=dict
    )
    live: bool = True
    library_beta: bool = False
    certificate_valid: bool = True
    notices_seen: bool = True
    other_owner_confirmed: bool = True
    already_sent: bool = False


class BlockerCase(Schema):
    name: str
    year: BlockerYear
    purpose: Literal["send", "test_send"] = "send"
    blockers: list[BlockerCode]
    warnings: list[WarningCode] = Field(default_factory=list)
    waivable: dict[BlockerCode, str] = Field(default_factory=dict)
    recorded_waivers: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _shape(self) -> BlockerCase:
        if self.purpose == "test_send" and set(self.blockers) & REAL_ONLY_BLOCKERS:
            raise ValueError("a test send has none of the real-send-only blockers")
        if not set(self.waivable) <= set(self.blockers):
            raise ValueError("a waivable code is one of the case's blockers")
        return self


class BlockerFixture(Schema):
    cases: list[BlockerCase]


# --- elster_belege.yaml ---------------------------------------------------------------

VastType = Literal[
    "VaSt_LStB",
    "VaSt_LErsL",
    "VaSt_KRV",
    "VaSt_RIE",
    "VaSt_RUE",
    "VaSt_Pers1",
    "VaSt_Pers2",
    "VaSt_Pers3",
    "VaSt_RBM",
    "VaSt_VWL",
    "VaSt_FSA",
    "VaSt_ZUS",
    "VaSt_GDB",
    "VaSt_XYZ",
]  # fmt: skip  (VaSt_XYZ: a type the app does not know, for kept_unparsed)


class AppRow(Schema):
    id: str
    kind: Literal["wage_certificate", "replacement_income"]
    owner: Literal["A", "B"]
    employer: str | None = None
    period: tuple[date, date] | None = None
    gross: NonNegativeMoney | None = None
    income_tax: NonNegativeMoney | None = None
    benefit: str | None = None
    amount: NonNegativeMoney | None = None
    booked: NonNegativeMoney | None = None
    confirmed: bool = False


class Fetched(Schema):
    id: str
    type: VastType
    owner: Literal["A", "B"]
    employer: str | None = None
    period: tuple[date, date] | None = None
    gross: NonNegativeMoney | None = None
    income_tax: NonNegativeMoney | None = None
    benefit: str | None = None
    amount: NonNegativeMoney | None = None
    master_data: dict[str, str | date] | None = None


class Difference(Schema):
    field: str
    app: NonNegativeMoney
    elster: NonNegativeMoney


class BelegOutcome(Schema):
    fetched: str | None = None
    app: str | None = None
    outcome: Literal[
        "confirmed", "differs", "proposed", "missing_at_elster", "kept_unparsed",
        "identity_proposed",
    ]  # fmt: skip
    differences: list[Difference] = Field(default_factory=list)
    identity_fields: list[str] = Field(default_factory=list)
    app_row_unchanged: bool = False

    @model_validator(mode="after")
    def _shape(self) -> BelegOutcome:
        if (self.outcome == "differs") != bool(self.differences):
            raise ValueError("a difference names its fields, no other outcome does")
        needs_app = self.outcome in ("confirmed", "differs", "missing_at_elster")
        if needs_app != (self.app is not None):
            raise ValueError("an outcome about an app row names it")
        if (self.outcome == "missing_at_elster") != (self.fetched is None):
            raise ValueError("every outcome but missing_at_elster names the fetched one")
        return self


class BelegCase(Schema):
    name: str
    app: list[AppRow]
    fetched: list[Fetched]
    outcomes: list[BelegOutcome]

    @model_validator(mode="after")
    def _refs(self) -> BelegCase:
        app_ids = {r.id for r in self.app}
        fetched_ids = {f.id for f in self.fetched}
        for o in self.outcomes:
            if o.app is not None and o.app not in app_ids:
                raise ValueError(f"{self.name}: unknown app row {o.app}")
            if o.fetched is not None and o.fetched not in fetched_ids:
                raise ValueError(f"{self.name}: unknown fetched {o.fetched}")
        if {o.fetched for o in self.outcomes if o.fetched} != fetched_ids:
            raise ValueError(f"{self.name}: every fetched certificate has an outcome")
        return self


class BelegFixture(Schema):
    cases: list[BelegCase]


# --- elster_send_state.yaml -----------------------------------------------------------


class ConfirmRow(Schema):
    role: Literal["sender", "other_owner", "waiver"]
    hash: str | None = None
    waiver_key: WaiverKey | None = None


class TransmissionRow(Schema):
    id: str | None = None
    purpose: Literal["validate", "test_send", "send", "permission", "unlock", "fetch"]
    phase: Literal["started", "finished", "answered"]
    hash: str | None = None
    follows: str | None = None
    outcome: Literal["ok", "rejected", "failed", "unknown", "not_arrived"] | None = None
    test_mark: bool

    @model_validator(mode="after")
    def _shape(self) -> TransmissionRow:
        if (self.phase == "started") != (self.outcome is None):
            raise ValueError("a finished or answered row has an outcome, a started row none")
        if self.phase == "answered" and (
            self.outcome not in ("ok", "not_arrived") or self.follows is None
        ):
            raise ValueError("an answer follows its call and says whether it arrived")
        if self.phase == "finished" and self.outcome == "not_arrived":
            raise ValueError("only a person answers „not arrived“")
        if (self.purpose == "test_send") != self.test_mark and self.purpose in (
            "send",
            "test_send",
        ):
            raise ValueError("a test send carries the test mark, a real send none")
        return self


class LogRow(Schema):
    confirm: ConfirmRow | None = None
    transmission: TransmissionRow | None = None

    @model_validator(mode="after")
    def _one(self) -> LogRow:
        if (self.confirm is None) == (self.transmission is None):
            raise ValueError("a log row is a confirmation or a transmission")
        return self


class SendAction(Schema):
    hash: str
    test: bool
    pin: str | None = None


class Action(Schema):
    send: SendAction | None = None
    status: dict[str, Any] | None = None
    resolve_unknown: dict[str, bool] | None = None
    open_certificate: dict[str, str] | None = None
    runner: Literal["ok", "rejected", "crash"] | None = None


class SendState(Schema):
    live: bool = True
    library_beta: bool = False
    call_in_flight: bool = False


class SendCase(Schema):
    name: str
    state: SendState = SendState()
    log: list[LogRow] = Field(default_factory=list)
    current_hash: str | None = None
    certificate: dict[str, str] | None = None
    action: Action
    result: Literal["ok"] | BlockerCode | SendRefusal
    writes: list[LogRow] = Field(default_factory=list)
    status: Literal["outcome_unknown", "filed", "not_filed"] | None = None
    pin_absent_from: list[Literal["events", "rows", "log_lines", "response"]] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def _shape(self) -> SendCase:
        if self.result != "ok" and self.writes:
            raise ValueError("a refusal writes nothing")
        if self.pin_absent_from and (self.action.send is None or self.action.send.pin is None):
            raise ValueError("a PIN check names the PIN it looks for")
        return self


class SendFixture(Schema):
    cases: list[SendCase]


MODELS: dict[str, type[Schema]] = {
    "elster_mapping": MappingFixture,
    "elster_xml": XmlFixture,
    "elster_builder": BuilderFixture,
    "elster_blockers": BlockerFixture,
    "elster_belege": BelegFixture,
    "elster_send_state": SendFixture,
}


def load(name: str) -> Any:
    return MODELS[name].model_validate(raw(name))


# The cases each fixture must carry (spec §14; a file may carry more). A case renamed or
# dropped here is a spec change.
CASES = {
    "elster_mapping": {
        "mapping_loads_2026",
        "source_must_resolve",
        "key_mapped_once",
        "every_form_of_the_return_has_fields",
        "field_sheet_and_xml_share_keys",
    },
    "elster_xml": {
        "joint_two_employees_one_flat",
        "one_owner_no_pay",
        "child_born_in_year",
        "two_certificates_one_owner",
        "edaten_left_empty",
        "deviating_edata_sent",
        "whole_euro_fields_rounded_as_the_draft",
        "test_mark_only_when_test",
        "texts_escaped_and_cut_to_field_length",
        "no_field_without_a_source",
        # review of 14 Dec 2026 (Q-O424 as answered, findings 2 to 7, S1)
        "replacement_rows_sent_without_edaten",
        "v_sum_of_rounded_rows",
        "n_sum_of_rounded_rows",
        "living_area_in_whole_square_metres",
        "holiday_flat_answered",
    },
    "elster_builder": {
        "joint_two_employees_one_flat",
        "one_owner_no_pay",
        "child_born_in_year",
        "identity_missing_is_a_gap",
        "holiday_flat_unanswered_is_an_open_question",
        "holiday_flat_proposed_not_confirmed_is_open",
        "other_insurance_of_kind_other_is_a_gap",
        "v_rows_that_do_not_add_up_go_as_one_row",
        "church_tax_withheld_on_sonderausgaben",
        "removal_costs_on_anlage_n",
    },
    "elster_blockers": {
        "clean_year_no_blockers",
        "crypto_sold_within_a_year_blocks",
        "crypto_sold_after_a_year_ok",
        "staking_reward_blocks",
        "depot_sale_with_tax_withheld_ok",
        "distribution_without_tax_blocks",
        "capital_untaxed_answer_yes_blocks",
        "property_sold_within_ten_years_blocks",
        "pay_from_payslip_projection_blocks",
        "open_question_blocks",
        "mapping_provisional_blocks_real_not_test",
        "riester_yes_blocks_until_waived",
        "extraordinary_waived_ok_and_recorded",
        "prepayments_never_block",
        "open_deduction_proposals_warn_only",
        "private_insurance_blocks",
        "holiday_flat_unanswered_blocks",
        "holiday_flat_proposed_not_confirmed_blocks",
    },
    "elster_belege": {
        "wage_certificate_agrees_is_confirmed",
        "wage_certificate_differs_shows_both",
        "missing_in_app_is_proposed",
        "missing_at_elster_is_a_note",
        "two_employers_matched_by_period",
        "benefit_against_typed_and_booked",
        "master_data_proposes_identity",
        "unknown_certificate_kept_unparsed",
        "fetched_never_overwrites_a_confirmed_row",
    },
    "elster_send_state": {
        "send_needs_the_previewed_hash",
        "changed_fact_voids_the_confirmation",
        "other_owner_must_be_recorded",
        "live_switch_off_refuses_real",
        "beta_library_refuses_real",
        "started_without_finished_is_unknown",
        "unknown_is_never_retried",
        "second_real_send_refused",
        "test_send_never_counts_as_filed",
        "pin_absent_from_events_logs_and_rows",
        "certificate_bound_to_workspace_and_owner",
        # review of 14 Dec 2026 (D695 as amended, §10)
        "unknown_answered_not_arrived",
        "new_send_after_not_arrived_needs_new_confirmations",
        "runner_crash_during_send_is_unknown",
        "finished_unknown_in_the_log_is_unknown",
        "answer_refused_when_nothing_is_unknown",
        "answer_refused_when_already_answered",
        "not_arrived_refused_while_a_call_is_in_flight",
    },
}
