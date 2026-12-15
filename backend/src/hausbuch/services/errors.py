"""Errors shared by the service commands."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy.exc import IntegrityError

from hausbuch.rules.errors import (
    HOUSEHOLD_SCENARIO_BUDGET_COLLISION,
    HOUSEHOLD_SCENARIO_BUDGET_PROPOSAL_CHANGED,
    TENANT_IBAN_PROPOSAL_STALE,
    RuleError,
)
from hausbuch.schemas.api import BudgetCollision
from hausbuch.schemas.document import RetentionResult
from hausbuch.schemas.enums import EntityType


class NotFoundError(LookupError):
    """The entity does not exist in the current workspace (or RLS hides it).

    entity_type is an EntityType, or a plain name for rows that carry no events of their own
    (e.g. "rent_schedule", "price_split").
    """

    def __init__(self, entity_type: EntityType | str, entity_id: UUID) -> None:
        super().__init__(f"{entity_type} {entity_id} not found")
        self.entity_type = entity_type
        self.entity_id = entity_id


class RuleViolationError(RuleError):
    """A service-layer invariant failed (tests/fixtures/phase1/validation.yaml); nothing was
    written. A RuleError, so `code` is the stable error code; `codes` lists every one."""

    def __init__(self, codes: Sequence[str], message: str) -> None:
        super().__init__(codes[0], f"{message}: {', '.join(codes)}")
        self.codes = tuple(codes)


class BudgetCollisionError(RuleViolationError):
    """household_scenario.budget_collision (phase 10 §7.15 (g), 3 Dec 2026): the budget
    categories a save and a spending change both plan, which the API returns in
    ErrorResponse.collisions. Nothing was written."""

    def __init__(self, collisions: Sequence[BudgetCollision]) -> None:
        keys = ", ".join(c.key.value for c in collisions)
        super().__init__(
            [HOUSEHOLD_SCENARIO_BUDGET_COLLISION],
            f"a spending change also plans {keys}; say which amount to keep",
        )
        self.collisions = tuple(collisions)


def require_valid(codes: Sequence[str], message: str) -> None:
    """Raise RuleViolationError if a validation check returned any error codes."""
    if codes:
        raise RuleViolationError(codes, message)


class ConflictError(ValueError):
    """The command conflicts with stored state (an overlapping tenancy, a duplicate label, a
    row already superseded). Nothing was written; the transaction must be rolled back."""

    def __init__(self, message: str, *, constraint: str | None = None) -> None:
        super().__init__(message)
        self.constraint = constraint


class ElsterRefusedError(ConflictError):
    """Phase 12 §9-§10: a call to ELSTER or an act the year's state does not allow (409):
    `code` the first reason (elster.preview_stale, elster.call_in_flight, a blocker, …),
    `codes` every blocker when the check refused. Nothing was written."""

    def __init__(self, code: str, codes: list[str] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.codes = codes or [code]


class BudgetProposalChangedError(ConflictError):
    """household_scenario.budget_proposal_changed (phase 10 §7.18 (c), D349): a save of the
    proposal as a screen showed it, which is no longer the proposal today (its fingerprint
    differs). Nothing was written; the screen reads the proposal again."""

    code = HOUSEHOLD_SCENARIO_BUDGET_PROPOSAL_CHANGED

    def __init__(self) -> None:
        super().__init__("the proposal changed since it was read; read it again and save")


class IbanProposalStaleError(ConflictError):
    """tenant.iban_proposal_stale (phase 10 §7.38 (e), D537): „Übernehmen“ named a bank line
    that is no longer the tenant's IBAN proposal. Nothing was written; the page reads the
    proposal again."""

    code = TENANT_IBAN_PROPOSAL_STALE

    def __init__(self) -> None:
        super().__init__("the IBAN proposal changed since it was read; read it again")


class TenancyOverlapError(ConflictError):
    """Another tenancy of the same unit overlaps these dates (both ends inclusive)."""


class RetentionHoldError(ConflictError):
    """The data is still under a retention hold, so it may not be deleted yet.

    result: the retention decision that refused it (a hold, or a retain_until not yet past).
    """

    def __init__(self, message: str, *, result: RetentionResult) -> None:
        super().__init__(message)
        self.result = result


def violated_constraint(exc: IntegrityError) -> str | None:
    """The name of the constraint Postgres reported, if any."""
    diag = getattr(exc.orig, "diag", None)
    return getattr(diag, "constraint_name", None)
