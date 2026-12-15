"""The return's inputs read from a workspace (docs/phases/phase-12.md §15 step 2): every
owner's Anlage N draft, every property's Anlage V draft, the year's return_input facts, the
yearly answers and the decrypted identities (`filer_identity`, D692), read once into
`ElsterBuildInputs` for the pure builder. Nothing is written.

Person A is the owner who sends (Q-O433 (a), `person_a`): the owner chosen in Einstellungen ›
ELSTER, else the one whose certificate is stored, else the first by name; B is the other.

The drafts are the ones the tax pages compute (services.return_inputs.anlage_n_draft,
services.tax.anlage_v_draft), from one read of the owners' facts. An owner without pay
has no Anlage N: „Kein Arbeitslohn“ (D195) says so, while no pay source at all
(anlage_n.no_pay) is the builder's gap „Lohnsteuerbescheinigung fehlt“ (D705 (6)). A
property outside the year has no Anlage V. The Anlage V's rows (`VRowDetail`) are not read
yet: each line goes out as one row under its label (D702's fallback), so no figure differs
from the draft.

Identity values are sealed like the bank PIN (D691): AES-256-GCM, the key derived from the
session key with its own label, the AAD binding the workspace, the subject and its record. A
row that does not open counts as missing (a gap), never as a guess.
"""

from __future__ import annotations

import calendar
import json
from datetime import date
from uuid import UUID

from sqlalchemy import Connection, select

from hausbuch.db.tables import elster_certificate as certificate_table
from hausbuch.db.tables import filer_identity as identity_table
from hausbuch.db.tables import workspace as workspace_table
from hausbuch.rules.errors import (
    ANLAGE_N_NO_PAY,
    ANLAGE_N_NO_PAY_DECLARED,
    TAX_YEAR_NOT_AVAILABLE,
    RuleError,
)
from hausbuch.rules.tax import questionnaire as questions
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.anlage_n._base import SPANNING_KINDS, rules_for
from hausbuch.rules.tax.anlage_n.children import child_months, children_months
from hausbuch.rules.tax.elster.maintenance import CODES as MEANS_CODES
from hausbuch.rules.tax.elster.maintenance import means_proposal
from hausbuch.rules.tax.elster.offices import state_of
from hausbuch.schemas.elster import (
    ChildFiling,
    ChildIdentity,
    ElsterBuildInputs,
    FilingAnswer,
    HouseholdFiling,
    HouseholdIdentity,
    OwnerFiling,
    OwnerIdentity,
    PropertyFiling,
    SupportedPersonFiling,
    SupportedPersonIdentity,
)
from hausbuch.schemas.employment import ChildFact, ReturnInputFact
from hausbuch.schemas.enums import ReturnInputKind
from hausbuch.settings import Settings

from .bank_credentials import Sealed, _aad, derive_key, seal, unseal
from .owners import list_owners
from .properties import list_properties
from .questionnaire import current_answers, long_term_let
from .return_inputs import (
    anlage_n_draft,
    booked_lines,
    chain_roots,
    current_rows,
    owner_facts,
)
from .tax import anlage_v_draft

IDENTITY_INFO = b"hausbuch/elster-identity/v1"
KEY_VERSION = 1
COPYRIGHT = "Hausbuch"
_IDENTITY = {
    "owner": OwnerIdentity,
    "household": HouseholdIdentity,
    "child": ChildIdentity,
    "supported_person": SupportedPersonIdentity,  # D707
}


def identity_key(settings: Settings) -> bytes:
    return derive_key(settings.session_key, IDENTITY_INFO)


def identity_aad(workspace_id: UUID, subject: str, subject_id: UUID | None) -> bytes:
    return _aad("elster-identity", str(workspace_id), subject, str(subject_id or ""))


def seal_identity(
    settings: Settings,
    workspace_id: UUID,
    subject: str,
    subject_id: UUID | None,
    identity: OwnerIdentity | HouseholdIdentity | ChildIdentity,
) -> Sealed:
    """The sealed values of one identity row (the writer of step 5 and the tests use it)."""
    plaintext = identity.model_dump_json(exclude_none=True)
    return seal(identity_key(settings), plaintext, identity_aad(workspace_id, subject, subject_id))


def current_identities(
    conn: Connection, settings: Settings
) -> dict[tuple[str, UUID | None], tuple[UUID, object]]:
    """(subject, owner or child id) → (row id, identity) of every current row that opens."""
    rows = conn.execute(select(identity_table)).all()
    superseded = {r.supersedes_id for r in rows if r.supersedes_id is not None}
    key = identity_key(settings)
    out: dict[tuple[str, UUID | None], tuple[UUID, object]] = {}
    for r in rows:
        if r.id in superseded or r.key_version != KEY_VERSION:
            continue
        subject_id = r.owner_id if r.subject == "owner" else r.child_input_id
        text = unseal(
            key, r.nonce, r.ciphertext, identity_aad(r.workspace_id, r.subject, subject_id)
        )
        if text is None:
            continue
        try:
            identity = _IDENTITY[r.subject].model_validate(json.loads(text))
        except (ValueError, KeyError):  # pydantic's ValidationError is a ValueError
            continue  # a row that no longer fits the schema is missing: a gap, never a guess
        out[(r.subject, subject_id)] = (r.id, identity)
    return out


def person_a(conn: Connection, owners: list | None = None) -> UUID | None:
    """Person A of the joint return (Q-O433 (a)): the owner chosen in Einstellungen › ELSTER
    (`workspace.elster_sender_owner_id`), else the first owner by name whose certificate is
    stored, else the first owner by name (step 2's order). None: no owner."""
    owners = list_owners(conn) if owners is None else owners
    ids = [o.id for o in owners]
    chosen = conn.execute(select(workspace_table.c.elster_sender_owner_id)).scalar_one_or_none()
    if chosen in ids:
        return chosen
    stored = set(conn.execute(select(certificate_table.c.owner_id)).scalars())
    return next((i for i in ids if i in stored), ids[0] if ids else None)


def ordered_owners(conn: Connection) -> list:
    """The owners as the return places them: Person A first, then the others by name."""
    owners = list_owners(conn)
    first = person_a(conn, owners)
    return sorted(owners, key=lambda o: o.id != first)  # stable: the rest stay by name


def _year_facts(rows: list[ReturnInputFact], tax_year: int) -> list[ReturnInputFact]:
    """The year's rows, and the spanning ones (a child, an item written off over years) still
    counting in it by the rule the drafts use (questionnaire.in_force)."""
    rule_set = rules_for(tax_year)
    return [
        r
        for r in rows
        if not r.withdrawn
        and (
            r.tax_year == tax_year
            if r.kind not in SPANNING_KINDS
            else r.tax_year <= tax_year and questions.in_force(r, tax_year, rule_set)
        )
    ]


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _children(
    conn: Connection, facts: list[ReturnInputFact], identities, tax_year: int
) -> list[ChildFiling]:
    figures = registry.tariff(tax_year).children
    roots = chain_roots(conn, ReturnInputKind.CHILD)
    out = []
    for fact in facts:
        if fact.kind is not ReturnInputKind.CHILD or not isinstance(fact.value, ChildFact):
            continue
        child = fact.value
        months, _ = child_months(child, tax_year)
        if not months:
            continue
        born = child.born_on
        first = 1 if born.year < tax_year else born.month
        root = roots.get(fact.id, fact.id)
        found = identities.get(("child", root))
        out.append(
            ChildFiling(
                child_input_id=fact.id,
                identity_id=found[0] if found else None,
                identity=found[1] if found else ChildIdentity(),
                kindergeld_year=children_months([child], tax_year, figures).kindergeld
                if figures is not None
                else None,
                period_from=date(tax_year, first, 1),
                period_to=_month_end(tax_year, first + months - 1),
            )
        )
    return out


def _supported_persons(
    conn: Connection, facts: list[ReturnInputFact], identities
) -> list[SupportedPersonFiling]:
    """D707: each supported person of the year, keyed by the first row of its chain, with the
    identity keyed by it; read with one query whatever the number of persons."""
    mine = [f for f in facts if f.kind is ReturnInputKind.SUPPORTED_PERSON]
    if not mine:
        return []
    roots = chain_roots(conn, ReturnInputKind.SUPPORTED_PERSON)
    out = []
    for fact in mine:
        root = roots.get(fact.id, fact.id)
        found = identities.get(("supported_person", root))
        out.append(
            SupportedPersonFiling(
                person_input_id=root,
                input_id=fact.id,
                identity_id=found[0] if found else None,
                identity=found[1] if found else SupportedPersonIdentity(),
            )
        )
    return out


def _answers(conn: Connection, tax_year: int, property_ids: list[UUID]):
    """The household and owner answers, and per property its answers with the app's „Nein“
    proposal for the letting questions where every lease is long-term (not confirmed)."""
    stored = current_answers(conn, tax_year)
    general = [
        FilingAnswer(key=a.question_key, value=a.answer, answer_id=a.id, confirmed=True)
        for a in stored
        if a.property_id is None and a.answer in ("yes", "no")
    ]
    long_lets = set(long_term_let(conn, tax_year))
    per_property: dict[UUID, list[FilingAnswer]] = {}
    for pid in property_ids:
        mine = [
            FilingAnswer(key=a.question_key, value=a.answer, answer_id=a.id, confirmed=True)
            for a in stored
            if a.property_id == pid and a.answer in ("yes", "no")
        ]
        answered = {a.key for a in mine}
        if pid in long_lets:
            mine += [
                FilingAnswer(key=k, value="no", confirmed=False)
                for k in sorted(questions.LETTING_QUESTIONS - answered)
            ]
        per_property[pid] = mine
    return general, per_property


def build_inputs(
    conn: Connection,
    settings: Settings,
    tax_year: int,
    *,
    today: date,
    hersteller_id: str,
    test: bool = True,
) -> ElsterBuildInputs:
    """The workspace's return for `tax_year` as the builder takes it. Without a tax office of
    a known federal state the builder still runs and names every gap, but forms no XML."""
    identities = current_identities(conn, settings)
    household_found = identities.get(("household", None))
    household_identity = household_found[1] if household_found else HouseholdIdentity()
    state = state_of(household_identity.tax_office)
    all_facts = owner_facts(conn, tax_year)
    owners = []
    for place, owner in zip(("A", "B"), ordered_owners(conn)[:2], strict=False):
        try:
            draft = anlage_n_draft(conn, owner.id, tax_year=tax_year, facts=all_facts)
            pay = draft.gross_source or "none"
        except RuleError as err:
            if err.code not in (ANLAGE_N_NO_PAY, ANLAGE_N_NO_PAY_DECLARED):
                raise
            draft = None
            # D705 (6): „Kein Arbeitslohn“ is declared; no pay source at all is a gap
            pay = "declared_none" if err.code == ANLAGE_N_NO_PAY_DECLARED else "none"
        if draft is not None and draft.gross_source == "declared_none":
            draft = None
        found = identities.get(("owner", owner.id))
        owners.append(
            OwnerFiling(
                owner_id=owner.id,
                person=place,
                identity_id=found[0] if found else None,
                identity=found[1] if found else OwnerIdentity(),
                pay=pay,
                anlage_n=draft,
            )
        )
    facts = _year_facts(current_rows(conn), tax_year)
    from .elster_belege import kept_edaten  # step 4 (§11); elster_belege imports this module

    kept = kept_edaten(conn, tax_year, {o.owner_id: o.person for o in owners})
    property_ids = [p.id for p in list_properties(conn)]
    general, per_property = _answers(conn, tax_year, property_ids)
    properties = []
    for pid in property_ids:
        try:
            v = anlage_v_draft(conn, pid, tax_year=tax_year, today=today)
        except RuleError as err:
            if err.code != TAX_YEAR_NOT_AVAILABLE:
                raise
            continue
        properties.append(PropertyFiling(property_id=pid, draft=v, answers=per_property[pid]))
    return ElsterBuildInputs(
        tax_year=tax_year,
        test=test,
        hersteller_id=hersteller_id,
        copyright=COPYRIGHT,
        household=HouseholdFiling(
            identity_id=household_found[0] if household_found else None,
            identity=household_identity,
            state=state,
            joint=len(owners) == 2,
        ),
        owners=owners,
        properties=properties,
        children=_children(conn, facts, identities, tax_year),
        supported_persons=_supported_persons(conn, facts, identities),
        means_proposal=means_proposal(booked_lines(conn, tax_year, MEANS_CODES)),
        facts=facts,
        answers=general,
        kept_edaten=kept,
    )
