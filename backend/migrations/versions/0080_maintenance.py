"""Phase 12 step 2c, Anlage Unterhalt (D707 as built, 14 Dec 2026): what the form asks, stored.

No new table; three widenings:

- The household `return_input` kinds `supported_person` (one supported person's answers of a
  year; carried to the next year as a proposal a person confirms, Q-O440 (a)),
  `maintenance_payment` (one payment period: lines 13–15) and `maintenance_means` (the
  Opfergrenze block, lines 4–9, one per year) join `return_input_kind_check` and the household
  scope CHECK `return_input_check3` (0018's: owner_id is NULL exactly for a household kind);
  the two not carried join the not-carried CHECK `return_input_check5` (0038's and 0065's
  pattern; every CHECK keeps its name, so a downgrade restores 0065's exactly).
- The `filer_identity` subject `supported_person` joins `filer_identity_subject_check`; the
  named CHECK `filer_identity_subject` already anchors every subject other than owner and
  household on `child_input_id` (a `return_input` row), so a person's identity is anchored on
  the person's first row like a child's, and the root index covers it unchanged.

The downgrade is refused while a return input of a new kind or an identity of the new subject
exists (the 0025 guard), since the old CHECKs would refuse them and a downgrade never drops
data. It lifts FORCE RLS for each check, since the owner has no workspace set, and restores it.

Revision ID: 0080_maintenance
Revises: 0079_elster_draft_waivers
Create Date: 2026-12-14
"""

from alembic import op

revision = "0080_maintenance"
down_revision = "0079_elster_draft_waivers"
branch_labels = None
depends_on = None

# 0065's lists (OLD_KINDS + NEW_KIND, OLD_NOT_CARRIED + NEW_KIND there), in their order.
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
    "business_trip",
)
OLD_NOT_CARRIED = (
    "wage_certificate",
    "payslip",
    "replacement_income",
    "training",
    "child",
    "no_pay",
    "business_trip",
)
# 0018's household kinds, in its order.
OLD_HOUSEHOLD = ("child", "childcare_cost", "household_services", "special_expense")
OLD_SUBJECTS = ("owner", "household", "child")

NEW_KINDS = ("supported_person", "maintenance_payment", "maintenance_means")
NEW_NOT_CARRIED = ("maintenance_payment", "maintenance_means")
NEW_SUBJECT = "supported_person"


def _sql_list(names: tuple[str, ...]) -> str:
    return ", ".join(f"'{n}'" for n in names)


def _replace(table: str, name: str, condition: str) -> None:
    op.execute(f"ALTER TABLE {table} DROP CONSTRAINT {name}")
    op.execute(f"ALTER TABLE {table} ADD CONSTRAINT {name} CHECK ({condition})")


def _set(
    kinds: tuple[str, ...],
    not_carried: tuple[str, ...],
    household: tuple[str, ...],
    subjects: tuple[str, ...],
) -> None:
    _replace("return_input", "return_input_kind_check", f"kind IN ({_sql_list(kinds)})")
    _replace(
        "return_input",
        "return_input_check3",
        f"(owner_id IS NULL) = (kind IN ({_sql_list(household)}))",
    )
    _replace(
        "return_input",
        "return_input_check5",
        f"kind NOT IN ({_sql_list(not_carried)}) OR carried_from_id IS NULL",
    )
    _replace(
        "filer_identity", "filer_identity_subject_check", f"subject IN ({_sql_list(subjects)})"
    )


_DATA_CHECKS = (
    (
        "return_input",
        f"SELECT 1 FROM return_input WHERE kind IN ({_sql_list(NEW_KINDS)})",
        "a return input of a kind of 0080 exists",
    ),
    (
        "filer_identity",
        f"SELECT 1 FROM filer_identity WHERE subject = '{NEW_SUBJECT}'",
        "an identity of a supported person exists",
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
    _set(
        (*OLD_KINDS, *NEW_KINDS),
        (*OLD_NOT_CARRIED, *NEW_NOT_CARRIED),
        (*OLD_HOUSEHOLD, *NEW_KINDS),
        (*OLD_SUBJECTS, NEW_SUBJECT),
    )


def downgrade() -> None:
    op.execute(REFUSE_IF_DATA)
    _set(OLD_KINDS, OLD_NOT_CARRIED, OLD_HOUSEHOLD, OLD_SUBJECTS)
