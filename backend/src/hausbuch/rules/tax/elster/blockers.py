"""The check before sending (docs/phases/phase-12.md §9, D697, D700, D703; fixtures
elster_blockers.yaml). Pure: what `ElsterCheckInputs` holds in, every blocker and warning out,
the builder's gaps and open questions merged in.

- Income the app cannot declare (never waivable): a coin sold, swapped or spent within a year
  of buying it (rules/lots.within_holding_period), staking, lending or airdrop income, capital
  income without the tax withheld (or the answer „yes“ to `household.capital_untaxed`), a
  property sold within ten years (rules/tax/spekulation), and the answer „yes“ to
  `household.other_income`.
- Figures not final: pay from a payslip projection or an expected figure, a provisional mapping
  or rule file (a real send only), an open question, a gap the builder found.
- Claims of a form not built yet (D700, D703): a „yes“ to extraordinary burdens, Riester or
  maintenance, and a job-related removal with no cost recorded, each `elster.form_planned` with
  its waiver key until a person waives it for the year.
- Private health insurance: the Anlage Vorsorgeaufwand's private block is not mapped.
- The state: already sent, an outcome unknown, the live switch off, a beta library, no valid
  certificate, notices unseen, the other owner not confirmed; ERiC refuses a year before it has
  ended, test mark or not (§3a).
- Warnings only: open deduction proposals of phase 11, a kept difference to a fetched
  certificate, a refund that changed by more than half. Prepayments never block.
"""

from datetime import date

from hausbuch.rules.lots import within_holding_period
from hausbuch.rules.tax.spekulation import tax_free_from
from hausbuch.schemas.elster import (
    REAL_ONLY_BLOCKERS,
    ElsterCheckInputs,
    ElsterIssue,
    WaiverKey,
)
from hausbuch.schemas.tax import RuleSet

# The yearly question whose „yes“ claims a form not built yet, and its waiver key (D700).
PLANNED_FORMS: dict[str, WaiverKey] = {
    "household.extraordinary": "extraordinary",
    "household.riester": "riester",
    "household.maintenance": "maintenance",
}
JOB_MOVE_QUESTION = "owner.job_move"


def _blocker(code: str, waiver: WaiverKey | None = None, **params: str) -> ElsterIssue:
    return ElsterIssue(code=code, severity="blocker", waiver_key=waiver, params=params)


def _warning(code: str, **params: str) -> ElsterIssue:
    return ElsterIssue(code=code, severity="warning", params=params)


def check(inputs: ElsterCheckInputs, rule_set: RuleSet) -> list[ElsterIssue]:
    """Every blocker and warning for sending the year (a test send skips the real-only ones)."""
    year, yes = inputs.tax_year, {k for k, v in inputs.answers.items() if v == "yes"}
    out: list[ElsterIssue] = []

    def add(issue: ElsterIssue) -> None:
        if inputs.purpose == "test_send" and issue.code in REAL_ONLY_BLOCKERS:
            return
        if all(
            (i.code, i.params, i.waiver_key) != (issue.code, issue.params, issue.waiver_key)
            for i in out
        ):
            out.append(issue)

    # income the app cannot declare
    if any(
        d.sold_on.year == year and within_holding_period(d.bought_on, d.sold_on)
        for d in inputs.crypto_disposals
    ):
        add(_blocker("elster.crypto_disposal"))
    if any(day.year == year for day in inputs.crypto_rewards):
        add(_blocker("elster.crypto_rewards"))
    if any(not c.tax_withheld for c in inputs.capital) or "household.capital_untaxed" in yes:
        add(_blocker("elster.capital_untaxed"))
    if any(
        p.sold_on.year == year and p.sold_on < tax_free_from(p.bought_on, rule_set)
        for p in inputs.properties_sold
    ):
        add(_blocker("elster.property_sold"))
    if "household.other_income" in yes:
        add(_blocker("elster.other_income"))

    # figures that are not final
    for person, pay in sorted(inputs.pay.items()):
        if pay in ("payslip", "expected"):
            add(_blocker("elster.pay_projected", person=person))
    if inputs.mapping_status == "provisional":
        add(_blocker("elster.mapping_provisional"))
    if inputs.rule_files_provisional:
        add(_blocker("elster.rule_provisional"))
    for key in sorted(set(inputs.open_questions)):
        add(_blocker("elster.questions_open", key=key))
    for issue in inputs.build_issues:
        add(issue)
    for person, kind in sorted(inputs.insurance.items()):
        if kind == "private":
            add(_blocker("elster.private_insurance", person=person))

    # claims of a form not built yet, until waived (D700)
    for key, waiver in PLANNED_FORMS.items():
        if key in yes and waiver not in inputs.waivers:
            add(_blocker("elster.form_planned", waiver, key=key))
    if (
        JOB_MOVE_QUESTION in yes
        and not inputs.job_move_recorded
        and "job_move" not in inputs.waivers
    ):
        add(_blocker("elster.form_planned", "job_move", key=JOB_MOVE_QUESTION))

    # the state
    if inputs.already_sent:
        add(_blocker("elster.already_sent"))
    if inputs.outcome_unknown:
        add(_blocker("elster.outcome_unknown"))
    if not inputs.live:
        add(_blocker("elster.live_off"))
    if inputs.library_beta:
        add(_blocker("elster.library_beta"))
    if not inputs.certificate_valid:
        add(_blocker("elster.certificate_missing_or_expired"))
    if not inputs.notices_seen:
        add(_blocker("elster.notices_unseen"))
    if not inputs.other_owner_confirmed:
        add(_blocker("elster.other_owner_unconfirmed"))
    if inputs.today < date(year + 1, 1, 1):
        add(_blocker("elster.before_year_end"))

    # warnings
    if inputs.deduction_proposals_open:
        add(_warning("elster.deduction_proposals_open", count=str(inputs.deduction_proposals_open)))
    if inputs.beleg_differs_kept:
        add(_warning("elster.beleg_differs_kept"))
    if inputs.refund_changed:
        add(_warning("elster.refund_changed"))
    return out
