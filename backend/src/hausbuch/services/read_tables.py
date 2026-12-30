"""The tables each kept part reads (phase 10 §7.23 (f), D355).

services.plan_inputs keeps a part under the versions of the tables its kind (the key's first
item) declares here, so it survives a write to any other table (migration 0062 counts the
writes per workspace and table). A kind missing here is kept under the whole data version, as
before §7.23 (f): a read that is not declared is never served stale, only kept for less long.

A declaration must name every table the read scans, its joins and subqueries included; a part
read inside another part adds its own tables to the outer one by itself (plan_inputs `_joins`),
so a declaration names only what its own SQL reads. With HAUSBUCH_RECORD_READS=1 the tests check
each read against Postgres' own scan counts (pg_stat_xact_user_tables) and fail on a table
outside its declaration (plan_inputs.UndeclaredRead). The tables were taken from those counts
over the test suites and the live data's pages (6 Dec 2026). A table without 0062's marks
(auth_session, auth_passkey, member_locale, the tables without a workspace) never moves a
version: a read of one stays undeclared.

What no scan count sees: a value read before the part and handed to its read as an argument
that its key does not carry (the reserve's rows are read from the net worth the caller read).
`USES` names, per kind, the kinds whose values its read takes that way: the part adds the
tables of every part of those kinds read earlier in the same call, and is kept under the whole
version when none was (or one of them was). A new read that takes another part's value must be
named there.
"""

from collections.abc import Hashable

# kind -> the tables its read scans
TABLES: dict[str, frozenset[str]] = {
    "account_kinds": frozenset({"account"}),
    "adopted_paths": frozenset({"household_scenario"}),  # §7.27, D378
    "advice_mode": frozenset({"workspace"}),
    "assessed": frozenset({"income_input"}),
    "assets_overview": frozenset(
        {
            "account",
            "allocation",
            "asset",
            "asset_movement",
            "bank_connection",
            "bank_sync",
            "holding_statement",
            "household_scenario",
            "movement_group",
            "price",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
    "assets_performance": frozenset(
        {
            "account",
            "allocation",
            "asset",
            "asset_movement",
            "bank_connection",
            "bank_sync",
            "holding_statement",
            "household_scenario",
            "loan",
            "movement_group",
            "price",
            "projection_scenario",
            "property",
            "property_ownership",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
    "assets_performance_on": frozenset(
        {
            "account",
            "allocation",
            "asset",
            "asset_movement",
            "bank_connection",
            "bank_sync",
            "holding_statement",
            "household_scenario",
            "loan",
            "movement_group",
            "price",
            "projection_scenario",
            "property",
            "property_ownership",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
    "assets_positions": frozenset(
        {"account", "asset", "asset_movement", "holding_statement", "movement_group", "price"}
    ),
    "balances": frozenset(
        {
            "account",
            "allocation",
            "asset_movement",
            "bank_connection",
            "bank_sync",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
    "budget_keep": frozenset({"budget_keep"}),
    # services.reminders.facts (§7.30 (c), D406)
    "reminder_facts": frozenset(
        {
            "account",
            "account_ownership",
            "allocation",
            "asset",
            "asset_movement",
            "bank_connection",
            "bank_sync",
            "carried_counterparty",
            "elster_certificate",
            "event:asset.sell_ready",
            "event:asset.sell_unready",
            "event:statement.imported",
            "holdings_export",
            "income_input",
            "loan",
            "owner",
            "price",
            "property",
            "questionnaire_answer",
            "reminder_ack",
            "return_input",
            "statement_import",
            "tax_input",
            "tenancy",
            "transaction",
            "transfer_link",
            "unit",
        }
    ),
    # services.judgements.kept_spending_lines, the month's private lines (§7.30 (d), D407)
    "spending_lines": frozenset(
        {"account", "allocation", "property_acquisition_cost", "transaction"}
    ),
    # services.depot.etf_overview, the ETF tab's funds and documents (§7.30 (b), D405)
    "etf_overview": frozenset(
        {
            "account",
            "asset",
            "asset_movement",
            "document",
            "holding_statement",
            "movement_import",
            "price",
            "proposal",
        }
    ),
    "checklist_facts": frozenset(
        {
            "allocation",
            "document",
            "document_link",
            "loan",
            "property",
            "property_acquisition_cost",
            "property_price_split",
            "tax_input",
            "tenancy",
            "transaction",
            "unit",
        }
    ),
    "coin_symbols": frozenset({"asset"}),
    "crypto_holdings": frozenset(
        {
            "account",
            "account_ownership",
            "allocation",
            "asset",
            "asset_movement",
            "bank_connection",
            "bank_sync",
            "event:statement.imported",
            "holding_statement",
            "household_scenario",
            "movement_group",
            "price",
            "statement_import",
            "transaction",
            "transfer_link",
            "wallet_address",
            "wallet_sync",
        }
    ),
    "current_links": frozenset({"allocation", "asset_movement", "transaction", "transfer_link"}),
    "extra_ibans": frozenset({"account_extra_iban"}),  # §7.47 2, D635
    "provider_groups": frozenset({"account"}),  # §7.47 12, D645
    "portfolio_answers": frozenset({"event"}),  # §7.47 12, D645
    "default_scenario": frozenset({"household_scenario"}),
    # §7.24 (b) 7, D361: every scenario row, the withdrawn and superseded too (play_effects)
    "scenario_history": frozenset({"household_scenario"}),
    "draft_facts": frozenset(
        {
            "account",
            "allocation",
            "document",
            "document_extraction",
            "document_link",
            "income_input",
            "loan",
            "property",
            "property_acquisition_cost",
            "property_ownership",
            "property_price_split",
            "rent_schedule",
            "statement_import",
            "tax_input",
            "tenancy",
            "transaction",
            "unit",
        }
    ),
    "fixed_budget_view": frozenset(
        {
            "account",
            "account_ownership",
            "allocation",
            "asset",
            "asset_movement",
            "bank_connection",
            "bank_sync",
            "budget_keep",
            "chain_pair",
            "document",
            "document_extraction",
            "document_link",
            "event:wallet.deposit_looked_up",
            "event:workspace.ai_consent_recorded",
            "event:workspace.settings_changed",
            "holding_statement",
            "household_scenario",
            "income_input",
            "loan",
            "movement_group",
            "owner",
            "payee_name",
            "price",
            "projection_scenario",
            "property",
            "property_acquisition_cost",
            "property_ownership",
            "property_price_split",
            "questionnaire_answer",
            "reference_return",
            "rent_schedule",
            "return_input",
            "spending_judgement",
            "spending_mark",
            "statement_import",
            "tax_input",
            "tenancy",
            "transaction",
            "transfer_link",
            "unit",
            "valuation_snapshot",
            "wallet_address",
            "workspace",
        }
    ),
    "flat_scenarios": frozenset(
        {
            "account",
            "allocation",
            "document",
            "document_extraction",
            "document_link",
            "income_input",
            "loan",
            "owner",
            "projection_scenario",
            "property",
            "property_acquisition_cost",
            "property_ownership",
            "property_price_split",
            "rent_schedule",
            "return_input",
            "statement_import",
            "tax_input",
            "tenancy",
            "transaction",
            "unit",
        }
    ),
    # phase 6 D708: each exchange's label and history end (services.net_worth._exchange_ends)
    "exchange_history_ends": frozenset({"account", "asset", "asset_movement", "movement_import"}),
    "history_ends": frozenset({"bank_sync", "statement_import", "transaction"}),
    "household_budget": frozenset(
        {
            "account",
            "allocation",
            "asset_movement",
            "event:workspace.ai_consent_recorded",
            "event:workspace.settings_changed",
            "household_scenario",
            "property_acquisition_cost",
            "spending_judgement",
            "spending_mark",
            "statement_import",
            "transaction",
            "transfer_link",
            "workspace",
        }
    ),
    "idle_cards": frozenset(
        {
            "account",
            "bank_sync",
            "carried_counterparty",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
    "match_evidence": frozenset({"document", "document_extraction", "document_link", "loan"}),
    "match_loans": frozenset({"loan"}),
    # §7.41 (a), D575: the parties' IBANs from tenant_iban, no longer from tenant.
    "match_tenancies": frozenset(
        {"rent_schedule", "tenancy", "tenancy_tenant", "tenant_iban", "unit"}
    ),
    "month_facts": frozenset(
        {
            "account",
            "allocation",
            "asset",
            "asset_movement",
            "bank_sync",
            "chain_pair",
            "event:wallet.deposit_looked_up",
            "movement_group",
            "statement_import",
            "transaction",
            "transfer_link",
            "wallet_address",
        }
    ),
    "months": frozenset(
        {
            "account",
            "allocation",
            "asset",
            "asset_movement",
            "bank_sync",
            "chain_pair",
            "event:wallet.deposit_looked_up",
            "event:workspace.ai_consent_recorded",
            "event:workspace.settings_changed",
            "movement_group",
            "property",
            "property_acquisition_cost",
            "spending_judgement",
            "spending_mark",
            "statement_import",
            "transaction",
            "transfer_link",
            "wallet_address",
            "workspace",
        }
    ),
    "name_lines": frozenset(
        {"account", "allocation", "carried_counterparty", "transaction", "transfer_link"}
    ),
    "net_worth": frozenset(
        {
            "account",
            "account_ownership",
            "allocation",
            "asset",
            "asset_movement",
            "bank_connection",
            "bank_sync",
            "carried_counterparty",
            "holding_statement",
            "loan",
            "movement_group",
            "owner",
            "price",
            "projection_scenario",
            "property",
            "property_ownership",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
    # services.transfers `_link_views` (§7.32 (a), D412): every current link's legs
    "link_views": frozenset(
        {
            "account",
            "allocation",
            "asset_movement",
            "carried_counterparty",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
    "net_worth_on": frozenset(
        {
            "account",
            "account_ownership",
            "allocation",
            "asset",
            "asset_movement",
            "bank_connection",
            "bank_sync",
            "carried_counterparty",
            "holding_statement",
            "loan",
            "movement_group",
            "owner",
            "price",
            "projection_scenario",
            "property",
            "property_ownership",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
    "one_off_ids": frozenset(
        {
            "account",
            "allocation",
            "event:workspace.ai_consent_recorded",
            "event:workspace.settings_changed",
            "property_acquisition_cost",
            "spending_judgement",
            "spending_mark",
            "transaction",
            "workspace",
        }
    ),
    "one_off_reading": frozenset(
        {
            "account",
            "allocation",
            "event:workspace.ai_consent_recorded",
            "event:workspace.settings_changed",
            "property_acquisition_cost",
            "spending_judgement",
            "spending_mark",
            "transaction",
            "workspace",
        }
    ),
    "open_transfers": frozenset(
        {
            "account",
            "allocation",
            "asset",
            "asset_movement",
            "bank_sync",
            "carried_counterparty",
            "chain_pair",
            # an unmatched exchange withdrawal's to-do (exchange.imports.withdrawal_history_todo)
            "event:account.withdrawal_history_checked",
            # a depot's printed IBAN for the tick (accounts.depot_printed_ibans, D625)
            "event:statement.imported",
            "event:transaction.allocated",
            "event:transaction.reallocated",
            "event:wallet.deposit_looked_up",
            "exchange_withdrawal_pair",
            "matching_rule",  # phase 10 D592 amended: the tick's payee check
            "movement_group",
            "statement_import",
            "transaction",
            "transfer_link",
            "wallet_address",
        }
    ),
    "own_account_hmacs": frozenset({"account"}),
    "plan_lines": frozenset(
        {
            "account",
            "allocation",
            "asset_movement",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
    "private_months": frozenset(
        {
            "account",
            "allocation",
            "asset_movement",
            "property_acquisition_cost",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
    # §7.55 3, D660: the stored names; the payee groups come from the part `recurring`
    "payee_names": frozenset({"payee_name"}),
    # Display-only fast-path: checks payee_name first and returns empty when no row exists
    "payee_names_display": frozenset({"payee_name"}),
    "purchase_payees": frozenset({"account", "allocation", "carried_counterparty", "transaction"}),
    # §7.24 (b) 7, D361: the rule over the part `recurring`, whose tables it joins; no SQL
    "recurring_found": frozenset(),
    # §7.55 3, D660: the payee groups over the part `recurring`; no SQL
    "recurring_groups": frozenset(),
    "recurring": frozenset(
        {
            "account",
            "allocation",
            "event:workspace.ai_consent_recorded",
            "event:workspace.settings_changed",
            "property_acquisition_cost",
            "spending_judgement",
            "spending_mark",
            "transaction",
            "workspace",
        }
    ),
    "reference_returns": frozenset({"reference_return"}),
    "rental_ids": frozenset({"account"}),
    "rental_months": frozenset({"account", "allocation", "property", "transaction"}),
    "reserve_balances": frozenset({"account", "account_ownership"}),
    "return_estimate": frozenset(
        {
            "account",
            "allocation",
            "document",
            "document_link",
            "income_input",
            "loan",
            "owner",
            "property",
            "property_acquisition_cost",
            "property_ownership",
            "questionnaire_answer",
            "return_input",
            "statement_import",
            "tax_input",
            "tenancy",
            "transaction",
            "unit",
        }
    ),
    "run": frozenset(
        {
            "account",
            "account_ownership",
            "asset",
            "loan",
            "owner",
            "property",
            "property_ownership",
            "valuation_snapshot",
        }
    ),
    # services.performance `_projection` (§7.32 (f), D417): one property's projection, nothing
    # overridden; what flat_scenarios reads for one property
    "property_projection": frozenset(
        {
            "account",
            "allocation",
            "document",
            "document_extraction",
            "document_link",
            "income_input",
            "loan",
            "owner",
            "projection_scenario",
            "property",
            "property_acquisition_cost",
            "property_ownership",
            "property_price_split",
            "rent_schedule",
            "return_input",
            "statement_import",
            "tax_input",
            "tenancy",
            "transaction",
            "unit",
        }
    ),
    # services.health `_newest_run_figures` (§7.32 (e), D416): every stored month-end, as "run"
    "run_figures": frozenset(
        {
            "account",
            "account_ownership",
            "asset",
            "loan",
            "owner",
            "property",
            "property_ownership",
            "valuation_snapshot",
        }
    ),
    "saving_links": frozenset(
        {
            "account",
            "allocation",
            "asset_movement",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
    "scenario": frozenset({"household_scenario"}),
    "transit": frozenset(
        {
            "account",
            "account_extra_iban",  # §7.47 2 and 11: an extra IBAN names its depot
            "allocation",
            "asset_movement",
            "carried_counterparty",
            "statement_import",
            "transaction",
            "transfer_link",
        }
    ),
}


# kind -> the kinds whose values its read takes as an argument outside its key (the doc above)
USES: dict[str, frozenset[str]] = {
    # services.plan/goal `_reserve_balances(c, balances)`: the run's or today's net worth
    "reserve_balances": frozenset({"net_worth", "run"}),
    # services.net_worth `_read_balances(c, on, reads)`: the transfers in transit and the
    # history's ends the call read before (kept on its `_Reads`), and the exchanges' history
    # ends (phase 6 D708), read only when a transfer may go to an exchange
    "balances": frozenset({"transit", "history_ends", "exchange_history_ends"}),
}


def declared(kind: Hashable) -> frozenset[str] | None:
    """The tables a kind's read scans; None: undeclared, kept under the whole version."""
    return TABLES.get(kind) if isinstance(kind, str) else None
