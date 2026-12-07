"""Phase 4b §16: business trips („Dienstreisen“), D397 and D398 (7 Dec 2026).

Luis, 6 Dec 2026: „This way we can separate business travel from holiday's which makes tax
calculation easier.“ Two widenings, no new table:

- The household code `hh_business_travel` („Dienstreisen“) joins the category CHECKs of
  `allocation.category`, `matching_rule.category` and `matching_rule_categories_check` (0012's
  element CHECK), the 0031, 0033, 0034, 0036 and 0037 pattern. No existing row or rule changes.
- The `return_input` kind `business_trip` (one trip of an owner, amending D107) joins
  `return_input_kind_check` and the not-carried CHECK `return_input_check5`, the 0038 pattern
  (both keep their names, so a downgrade restores 0038's exactly).

Chained after 0063 (main's head on 7 Dec 2026); 0064 was not on main then. If another
migration takes 0064 first, this file's down_revision moves to it at the rebase.

The downgrade is refused while an allocation, a learned rule or a return input uses a new value
(the 0025 guard), since the old CHECKs would refuse them and a downgrade never drops data. It
lifts FORCE RLS for each check, since the owner has no workspace set, and restores it (an
exception rolls the whole statement back, FORCE included).

Revision ID: 0065_business_trips
Revises: 0063_sell_ready_scope
Create Date: 2026-12-07
"""

import json

from alembic import op

revision = "0065_business_trips"
down_revision = "0063_sell_ready_scope"
branch_labels = None
depends_on = None

# 0037's list (OLD_CATEGORIES + NEW_CATEGORIES there), in its order.
OLD_CATEGORIES = (
    "rent_cold",
    "operating_costs_prepayment",
    "operating_costs_settlement",
    "deposit_in",
    "deposit_out",
    "owner_transfer_in",
    "owner_transfer_out",
    "loan_interest",
    "loan_principal",
    "loan_fees",
    "hausgeld_umlagefaehig",
    "hausgeld_verwaltung",
    "hausgeld_ruecklage",
    "grundsteuer",
    "insurance",
    "repairs",
    "renovation",
    "acquisition_cost",
    "professional_fees",
    "bank_fees",
    "other_income",
    "other_expense",
    "uncategorized",
    "loan_disbursement",
    "purchase_price",
    "property_management",
    "electricity",
    "hh_salary",
    "hh_child_benefit",
    "hh_tax_refund",
    "hh_capital_income",
    "hh_other_income",
    "hh_housing",
    "hh_groceries",
    "hh_family_child",
    "hh_mobility",
    "hh_insurance",
    "hh_subscriptions",
    "hh_leisure_travel",
    "hh_health",
    "hh_other",
    "hh_donation",
    "hh_household_services",
    "hh_childcare",
    "hh_property_cost",
    "hh_tax_payment",
    "internal_transfer_in",
    "internal_transfer_out",
    "hh_cash",
    "hh_credit_card",
    "security_purchase",
    "security_sale",
    "distribution",
    "capital_income_tax",
    "depot_fee",
    "hh_interest_fees",
    "hh_personal_care",
    "hh_clothing",
    "hh_dining",
    "hh_home",
    "hh_electronics",
    "hh_online_shopping",
    "hh_fees",
    "hh_gifts",
    "hh_family_transfers",
    "hh_telecom",
    "hh_work_education",
    "hh_sport",
    "hh_travel",
    "hh_investment",
    "hh_refund",
    "hh_fuel",
    "hh_streaming",
    "hh_music_audio",
    "hh_software",
    "hh_cloud",
    "hh_gaming",
    "hh_news",
    "hh_memberships",
    "hh_public_transport",
    "hh_taxi",
    "hh_parking",
    "hh_car_service",
    "hh_car_tax",
    "hh_supermarket",
    "hh_drugstore",
    "hh_bakery",
    "hh_restaurant",
    "hh_cafe",
    "hh_sweets",
    "hh_fast_food",
    "hh_delivery",
    "hh_rent",
    "hh_energy",
    "hh_broadcast_fee",
    "hh_flat_search",
    "hh_ins_car",
    "hh_ins_liability_contents",
    "hh_ins_health",
    "hh_ins_life",
    "hh_pharmacy",
    "hh_doctor",
    "hh_dental_optical",
    "hh_outings",
    "hh_books_media",
    "hh_hobbies",
    "hh_lodging",
    "hh_flights",
    "hh_kids_gear",
    "hh_toys",
    "hh_pregnancy_birth",
    "hh_mobile_phone",
    "hh_internet",
    "hh_postage",
    "hh_pay_tv",
    "hh_bar",
    "hh_investment_property",
    "hh_investment_securities",
    "hh_investment_crypto",
    "hh_investment_savings",
    "hh_car_purchase",
    "hh_wage_replacement",
)
NEW_CATEGORY = "hh_business_travel"

# 0038's lists (OLD_KINDS + its new kind, OLD_NOT_CARRIED + its new kind), in their order.
OLD_KINDS = (
    "wage_certificate",
    "payslip",
    "commute",
    "home_office",
    "work_room",
    "work_equipment",
    "telecom",
    "professional_association",
    "training",
    "other_expense",
    "other_insurance",
    "replacement_income",
    "vorsorge_override",
    "child",
    "childcare_cost",
    "household_services",
    "special_expense",
    "no_pay",
)
OLD_NOT_CARRIED = (
    "wage_certificate",
    "payslip",
    "replacement_income",
    "training",
    "child",
    "no_pay",
)
NEW_KIND = "business_trip"


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _set_value_list(table: str, column: str, names: tuple[str, ...]) -> None:
    """Replace a column's value-list CHECK, named <table>_<column>_check (no IF EXISTS)."""
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {table}_{column}_check")
    op.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {table}_{column}_check"
        f" CHECK ({column} IN ({_sql_list(names)}))"
    )


def _set_categories(names: tuple[str, ...]) -> None:
    _set_value_list("allocation", "category", names)
    _set_value_list("matching_rule", "category", names)
    known = json.dumps(list(names))
    op.execute("ALTER TABLE matching_rule DROP CONSTRAINT matching_rule_categories_check")
    op.execute(
        "ALTER TABLE matching_rule ADD CONSTRAINT matching_rule_categories_check CHECK ("
        " categories IS NULL OR (jsonb_typeof(categories) = 'array'"
        " AND jsonb_array_length(categories) >= 2"
        f" AND categories <@ '{known}'::jsonb))"
    )


def _set_kinds(kinds: tuple[str, ...], not_carried: tuple[str, ...]) -> None:
    op.execute("ALTER TABLE return_input DROP CONSTRAINT return_input_kind_check")
    op.execute(
        "ALTER TABLE return_input ADD CONSTRAINT return_input_kind_check"
        f" CHECK (kind IN ({_sql_list(kinds)}))"
    )
    op.execute("ALTER TABLE return_input DROP CONSTRAINT return_input_check5")
    op.execute(
        "ALTER TABLE return_input ADD CONSTRAINT return_input_check5"
        f" CHECK (kind NOT IN ({_sql_list(not_carried)}) OR carried_from_id IS NULL)"
    )


_DATA_CHECKS = (
    (
        "allocation",
        f"SELECT 1 FROM allocation WHERE category = '{NEW_CATEGORY}'",
        "an allocation uses the category of 0065",
    ),
    (
        "matching_rule",
        f"SELECT 1 FROM matching_rule WHERE category = '{NEW_CATEGORY}'"
        f" OR categories @> '[\"{NEW_CATEGORY}\"]'::jsonb",
        "a learned rule uses the category of 0065",
    ),
    (
        "return_input",
        f"SELECT 1 FROM return_input WHERE kind = '{NEW_KIND}'",
        "a return input of kind business_trip exists",
    ),
)
_CHECKED = tuple(dict.fromkeys(t for t, _, _ in _DATA_CHECKS))
REFUSE_IF_DATA = (
    "DO $$\nBEGIN"
    + "".join(f"\n    ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY;" for table in _CHECKED)
    + "".join(
        f"""
    IF EXISTS ({query}) THEN
        RAISE EXCEPTION 'downgrade of {revision} refused: {what}'
            USING ERRCODE = 'restrict_violation',
                  HINT = 'Export and remove the data first; a downgrade never drops data.';
    END IF;"""
        for _, query, what in _DATA_CHECKS
    )
    + "".join(f"\n    ALTER TABLE {table} FORCE ROW LEVEL SECURITY;" for table in _CHECKED)
    + "\nEND\n$$;"
)


def upgrade() -> None:
    _set_categories((*OLD_CATEGORIES, NEW_CATEGORY))
    _set_kinds((*OLD_KINDS, NEW_KIND), (*OLD_NOT_CARRIED, NEW_KIND))


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    _set_kinds(OLD_KINDS, OLD_NOT_CARRIED)
    _set_categories(OLD_CATEGORIES)
