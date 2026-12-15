"""What the check before sending reads (docs/phases/phase-12.md §9, `ElsterCheckInputs`),
gathered once from a workspace beside the builder's inputs. Nothing is written.

The year's facts as the blocking rules need them:

- **Coins** (phase 7's lot book at the year's end, `holdings.year_crypto_events`): each lot a
  `disposal` took with the day it was bought, and the staking rewards and airdrops. A
  disposal's units no lot covered count as bought that day (an unknown history never passes as
  tax-free). A fee paid in a coin and a cashback reward are not listed: §9 names sales, swaps,
  spends and staking, lending or airdrop income (a reading of this step, listed in its report).
- **Capital income**: every distribution (any asset), and every sale of a fund or a share, in
  the year, with whether capital-income tax was booked for it: the movement states a withheld
  amount (also 0 under an exemption order: the paying bank settled it), or its account has a
  `capital_income_tax` movement in the year.
- **A property sold**: `ownership_ended_on` in the year, bought on the purchase contract's day.
- **Answers**: the household's and the properties' confirmed answers by key (a property's „yes“
  counts for the year), each owner's own; the open questions are the questionnaire's open slots.
- **Pay, removal costs, private insurance** per owner A/B as the builder placed them: the pay
  source, an `other_expense` row of class `job_move`, a `vorsorge_override` row (a privately
  insured owner's own figures, phase 4b).
- **The drafts' findings** (`blockers.draft_findings`), the builder's to-dos, the mapping's
  and the rule files' status, the open deduction proposals of phase 11.

- **The Belegabruf** (step 4, §11): a difference to a fetched certificate a person kept
  („Meinen Wert behalten“, the builder's `kept_edaten`) is the warning; a fetched Riester
  certificate that intends a deduction counts as a „yes“ to `household.riester`.

Not built yet, always False: the refund that changed by more than half against last year (a
warning only).
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import Connection, select

from hausbuch.db.tables import asset as asset_table
from hausbuch.db.tables import asset_movement as movement_table
from hausbuch.rules.lots import berlin_day
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.elster import blockers
from hausbuch.schemas.elster import (
    CapitalIncome,
    ElsterBuild,
    ElsterBuildInputs,
    HeldDisposal,
)
from hausbuch.schemas.enums import ReturnInputKind
from hausbuch.schemas.household import AssetKind, MovementKind, MovementStatus
from hausbuch.schemas.tax import FormStatus

from .deductions import open_counts
from .holdings import year_crypto_events
from .properties import list_properties
from .questionnaire import current_answers, questionnaire_progress


def _capital(conn: Connection, tax_year: int) -> list[CapitalIncome]:
    """The year's distributions and fund or share sales, with whether tax was booked."""
    m, a = movement_table.c, asset_table.c
    start = datetime(tax_year, 1, 1) - timedelta(days=1)
    end = datetime(tax_year + 1, 1, 1) + timedelta(days=1)
    rows = conn.execute(
        select(m.account_id, m.kind, m.occurred_at, m.tax_withheld_eur, a.kind.label("asset_kind"))
        .join(asset_table, asset_table.c.id == m.asset_id)
        .where(
            m.status == MovementStatus.CONFIRMED.value,
            m.superseded_by.is_(None),
            a.spam.is_(False),
            m.kind.in_(
                [
                    MovementKind.DISTRIBUTION.value,
                    MovementKind.DISPOSAL.value,
                    MovementKind.CAPITAL_INCOME_TAX.value,
                ]
            ),
            m.occurred_at >= start,
            m.occurred_at < end,
        )
    ).all()
    in_year = [r for r in rows if berlin_day(r.occurred_at).year == tax_year]
    taxed = {r.account_id for r in in_year if r.kind == MovementKind.CAPITAL_INCOME_TAX.value}
    securities = {AssetKind.ETF.value, AssetKind.STOCK.value}
    out = []
    for r in in_year:
        if r.kind == MovementKind.DISTRIBUTION.value:
            kind: Literal["distribution", "sale"] = "distribution"
        elif r.kind == MovementKind.DISPOSAL.value and r.asset_kind in securities:
            kind = "sale"
        else:
            continue
        withheld = r.tax_withheld_eur is not None or r.account_id in taxed
        out.append(CapitalIncome(kind=kind, account_id=r.account_id, tax_withheld=withheld))
    return out


def _properties_sold(conn: Connection, tax_year: int) -> list[HeldDisposal]:
    return [
        HeldDisposal(bought_on=p.notarized_on, sold_on=p.ownership_ended_on)
        for p in list_properties(conn)
        if p.ownership_ended_on is not None and p.ownership_ended_on.year == tax_year
    ]


def _rule_files_provisional(tax_year: int) -> bool:
    """A rule file of the year still marked provisional: phase 3's form mapping."""
    try:
        return registry.rule_set(tax_year).form.status is FormStatus.PROVISIONAL
    except Exception:  # noqa: BLE001 - no rule file for the year: nothing final to send
        return True


def year_facts(
    conn: Connection, tax_year: int, inputs: ElsterBuildInputs, built: ElsterBuild
) -> dict:
    """The check's inputs that the year's facts give (ElsterCheckInputs without `today`,
    `purpose`, `waivers` and the send state, which the caller reads from the log)."""
    person_of = {o.owner_id: o.person for o in inputs.owners}
    answers: dict[str, str] = {}
    owner_answers: dict[str, dict[str, str]] = defaultdict(dict)
    for a in current_answers(conn, tax_year):
        if a.answer not in ("yes", "no", "not_applicable"):
            continue
        if a.owner_id is not None:
            if a.owner_id in person_of:
                owner_answers[person_of[a.owner_id]][a.question_key] = a.answer
        elif a.property_id is not None:
            if a.answer == "yes" or a.question_key not in answers:
                answers[a.question_key] = a.answer
        else:
            answers[a.question_key] = a.answer
    open_questions = sorted({q.key for q in questionnaire_progress(conn, tax_year).open})

    job_move: dict[str, bool] = {}
    insurance: dict[str, Literal["statutory", "private"]] = {}
    for fact in inputs.facts:
        person = person_of.get(fact.owner_id) if fact.owner_id is not None else None
        if person is None:
            continue
        if (
            fact.kind is ReturnInputKind.OTHER_EXPENSE
            and getattr(fact.value, "expense_class", None) == "job_move"
        ):
            job_move[person] = True
        elif fact.kind is ReturnInputKind.VORSORGE_OVERRIDE:
            insurance[person] = "private"
    for o in inputs.owners:
        insurance.setdefault(o.person, "statutory")

    from .elster_belege import has_kept_difference, pension_certificates  # imports services.elster

    disposals, rewards = year_crypto_events(conn, tax_year)
    counts = open_counts(conn, tax_year) or {}
    return dict(
        tax_year=tax_year,
        pay={o.person: o.pay for o in inputs.owners},
        crypto_disposals=[HeldDisposal(bought_on=b, sold_on=s) for b, s in disposals],
        crypto_rewards=rewards,
        capital=_capital(conn, tax_year),
        properties_sold=_properties_sold(conn, tax_year),
        answers=answers,
        owner_answers=dict(owner_answers),
        open_questions=open_questions,
        job_move_recorded=job_move,
        supported_persons=len(inputs.supported_persons),
        mapping_status=registry.elster_mapping(tax_year).status,
        rule_files_provisional=_rule_files_provisional(tax_year),
        insurance=insurance,
        draft_findings=blockers.draft_findings(inputs),
        deduction_proposals_open=sum(counts.values()),
        beleg_differs_kept=bool(inputs.kept_edaten) or has_kept_difference(conn, tax_year),
        refund_changed=False,
        pension_certificates=pension_certificates(conn, tax_year),
        build_issues=built.issues,
    )


def owner_ids(inputs: ElsterBuildInputs) -> dict[str, UUID]:
    """Person A or B → the owner's id, as the builder placed them."""
    return {o.person: o.owner_id for o in inputs.owners}
