"""Every Pydantic enum equals the CHECK constraint on the column it is stored in."""

import re
from enum import StrEnum

import pytest
from db.db_support import OWNER

from hausbuch.rules.web_push import PushCategory
from hausbuch.schemas import enums as E
from hausbuch.schemas.advice import AdviceMode, ExplanationReason, ExplanationStatus
from hausbuch.schemas.ai import AiJob
from hausbuch.schemas.allocation import AllocationCategory, AllocationMethod, SplitMethod
from hausbuch.schemas.app_secrets import AppSecretName
from hausbuch.schemas.bank import StatementFormat
from hausbuch.schemas.bank_sync import SyncStatus, SyncTrigger
from hausbuch.schemas.budget import BudgetKeepAnswer
from hausbuch.schemas.chain import (
    AddressKind,
    Chain,
    ChainPairKind,
    DecoderKind,
    GroupKind,
    GroupStatus,
    WalletSyncStatus,
)
from hausbuch.schemas.health import NameSource
from hausbuch.schemas.household import (
    AssetKind,
    HoldingSource,
    MovementImportFormat,
    MovementKind,
    MovementSource,
    MovementStatus,
    PriceSourceKind,
    TransferLinkKind,
    TransferMatchedBy,
)
from hausbuch.schemas.inbound_mail import InboundDecision
from hausbuch.schemas.property_purchase import MortgageSeriesKey
from hausbuch.schemas.push import PushDeliveryStatus
from hausbuch.schemas.recurring import (
    RecurringInterval,
    SpendingJudgementKind,
    SpendingMarkAnswer,
)
from hausbuch.schemas.reminders import (
    NotificationChannel,
    NotificationStatus,
    ReminderAckAction,
    ReminderScope,
)
from hausbuch.schemas.tax import FormStatus, TaxExportKind, TaxInputKind

COLUMNS: dict[tuple[str, str], type[StrEnum]] = {
    ("property", "kind"): E.PropertyKind,
    ("property_acquisition_cost", "kind"): E.AcquisitionCostKind,
    ("property_price_split", "source"): E.PriceSplitSource,
    ("tenancy", "rent_model"): E.RentModel,
    ("tenancy", "deposit_form"): E.DepositForm,
    ("tenancy_tenant", "role"): E.TenancyRole,
    ("rent_schedule", "reason"): E.RentChangeReason,
    ("document", "source"): E.DocumentSource,
    ("document", "type"): E.DocumentType,
    ("document", "subtype"): E.DocumentSubtype,
    ("document", "depot_kind"): E.DepotDocumentKind,  # 0027, phase 6 D177
    ("document_extraction", "source"): E.ExtractionSource,
    ("event", "actor_type"): E.ActorType,
    ("event", "entity_type"): E.EntityType,
    ("auth_invite", "purpose"): E.InvitePurpose,
    # Phase 2
    ("document_extraction", "kind"): E.ExtractionKind,
    ("ai_call", "job"): AiJob,
    ("proposal", "status"): E.ProposalStatus,
    ("proposal", "target_mode"): E.ProposalTargetMode,
    ("account", "source"): E.AccountSource,
    ("statement_import", "format"): StatementFormat,
    ("statement_import", "balance_source"): E.BalanceSource,
    ("statement_import", "status"): E.ImportStatus,
    ("transaction", "currency"): E.Currency,
    ("possible_duplicate", "status"): E.DuplicateStatus,
    ("allocation", "category"): AllocationCategory,
    ("allocation", "method"): AllocationMethod,
    ("allocation", "status"): E.AllocationStatus,
    ("matching_rule", "split_method"): SplitMethod,
    ("matching_rule", "category"): AllocationCategory,
    # Phase 3
    ("tenancy", "operating_costs_terms"): E.OperatingCostsTerms,
    ("tax_input", "kind"): TaxInputKind,
    ("tax_export", "kind"): TaxExportKind,
    ("tax_export", "form_status"): FormStatus,
    # Phase 4
    ("owner", "tax_state"): E.StateCode,
    ("income_input", "kind"): E.IncomeInputKind,
    # Phase 4b
    ("return_input", "kind"): E.ReturnInputKind,
    ("questionnaire_answer", "answer"): E.QuestionnaireAnswerValue,
    # Phase 5
    ("bank_sync", "trigger"): SyncTrigger,
    ("bank_sync", "status"): SyncStatus,
    ("bank_sync", "balance_source"): E.BalanceSource,
    ("inbound_mail", "decision"): InboundDecision,
    ("reminder_ack", "scope_type"): ReminderScope,
    ("reminder_ack", "action"): ReminderAckAction,
    ("notification", "channel"): NotificationChannel,
    ("notification", "status"): NotificationStatus,
    # Phase 6
    ("account", "kind"): E.AccountKind,
    ("account", "purpose"): E.AccountPurpose,
    ("account", "currency"): E.Currency,
    ("asset", "kind"): AssetKind,
    ("asset_movement", "kind"): MovementKind,
    ("asset_movement", "source"): MovementSource,
    ("asset_movement", "status"): MovementStatus,
    ("movement_import", "format"): MovementImportFormat,
    ("movement_import", "status"): E.ImportStatus,
    ("holding_statement", "source"): HoldingSource,
    ("transfer_link", "kind"): TransferLinkKind,
    ("transfer_link", "matched_by"): TransferMatchedBy,
    ("price", "source"): PriceSourceKind,
    # Phase 7 (0041)
    ("asset", "chain"): Chain,
    ("wallet_address", "chain"): Chain,
    ("wallet_address", "kind"): AddressKind,
    ("wallet_sync", "status"): WalletSyncStatus,
    ("movement_group", "chain"): Chain,
    ("movement_group", "kind"): GroupKind,
    ("movement_group", "status"): GroupStatus,
    ("chain_decoder", "chain"): Chain,
    ("chain_decoder", "kind"): DecoderKind,
    ("chain_pair", "kind"): ChainPairKind,
    ("chain_pair", "from_chain"): Chain,
    ("chain_pair", "to_chain"): Chain,
    # Phase 6 D260 (0045, widened by 0047)
    ("app_secret", "name"): AppSecretName,
    # Phase 9 (0048)
    ("workspace", "advice_mode"): AdviceMode,
    ("plan_explanation", "advice_mode"): AdviceMode,
    ("plan_explanation", "status"): ExplanationStatus,
    ("plan_explanation", "reason"): ExplanationReason,
    # Phase 10 wave 3 (0056)
    ("spending_mark", "series_interval"): RecurringInterval,
    ("spending_mark", "answer"): SpendingMarkAnswer,
    # Phase 10 §7.18 (0061)
    ("budget_keep", "series_interval"): RecurringInterval,
    ("budget_keep", "answer"): BudgetKeepAnswer,
    ("spending_judgement", "kind"): SpendingJudgementKind,
    ("spending_judgement", "interval"): RecurringInterval,
    # Phase 10 §7.55 3, D660 (0074)
    ("payee_name", "source"): NameSource,
    # Build 2 (0085)
    ("mortgage_rate_series", "series_key"): MortgageSeriesKey,
    # Native Web Push (0086)
    ("push_delivery", "category"): PushCategory,
    ("push_delivery", "status"): PushDeliveryStatus,
}


def _allowed_values(conn, table: str, column: str) -> set[str]:
    defs = [
        r[0]
        for r in conn.execute(
            """
        SELECT pg_get_constraintdef(c.oid)
        FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY (c.conkey)
        WHERE c.contype = 'c' AND c.conrelid = %s::regclass AND a.attname = %s
          AND array_length(c.conkey, 1) = 1
    """,
            (table, column),
        )
    ]
    # Postgres renders IN ('a', 'b') as = ANY (ARRAY[...]), and IN ('a') as = 'a'.
    single = re.compile(rf"CHECK \(\({column} = '[^']*'::text\)\)")
    lists = [d for d in defs if "ANY (ARRAY[" in d or single.fullmatch(d)]
    assert len(lists) == 1, f"expected one value-list CHECK on {table}.{column}, got {defs}"
    return set(re.findall(r"'([^']*)'::text", lists[0]))


@pytest.mark.parametrize(("table", "column"), sorted(COLUMNS), ids=lambda v: str(v))
def test_enum_matches_check_constraint(connect, table, column):
    with connect(OWNER) as conn:
        assert _allowed_values(conn, table, column) == {m.value for m in COLUMNS[(table, column)]}


def test_proposal_kind_is_every_extraction_kind_but_manual(connect):
    # A proposal is made from a reading; a manual extraction never is pre-filled, so its CHECK
    # lists every ExtractionKind but `manual`: a new kind (D130's general, management_contract)
    # must reach both constraints.
    with connect(OWNER) as conn:
        allowed = _allowed_values(conn, "proposal", "kind")
    assert allowed == {m.value for m in E.ExtractionKind} - {E.ExtractionKind.MANUAL.value}


def test_a_month_end_is_priced_by_every_price_source_but_spot(connect):
    # Phase 10 D291 (migration 0053): a price read on demand values today only, so the
    # month-end's CHECK lists every PriceSourceKind but `spot` and the database refuses one.
    with connect(OWNER) as conn:
        allowed = _allowed_values(conn, "valuation_snapshot", "price_source")
    assert allowed == {m.value for m in PriceSourceKind} - {PriceSourceKind.SPOT.value}


def test_link_targets_match_document_link_columns(connect):
    with connect(OWNER) as conn:
        cols = {
            r[0]
            for r in conn.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'document_link' AND column_name LIKE '%%\\_id'
        """)
        }
    # The document target's column is target_document_id (phase 3 D143, migration 0023):
    # document_id is the link's own document.
    expected = {
        "target_document_id" if t is E.LinkTarget.DOCUMENT else f"{t}_id" for t in E.LinkTarget
    }
    assert cols - {"id", "workspace_id", "document_id"} == expected
