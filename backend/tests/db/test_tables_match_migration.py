"""hausbuch.db.tables mirrors the migrated schema: same tables, columns, types, nullability,
server defaults and primary keys. The migration is the source of truth."""

import pytest
from db.db_support import OWNER, make_engine
from sqlalchemy import inspect
from sqlalchemy.dialects import postgresql

from hausbuch.db.tables import metadata

DIALECT = postgresql.dialect()


def _sql_type(type_) -> str:
    return type_.compile(dialect=DIALECT)


@pytest.fixture(scope="module")
def reflected(dbname):
    engine = make_engine(dbname, OWNER)
    try:
        with engine.connect() as conn:
            insp = inspect(conn)
            # Procrastinate's tables are the queue's, not mirrored (D20).
            names = {
                n
                for n in insp.get_table_names()
                if n != "alembic_version" and not n.startswith("procrastinate_")
            }
            yield {
                name: (
                    {c["name"]: c for c in insp.get_columns(name)},
                    insp.get_pk_constraint(name)["constrained_columns"],
                )
                for name in names
            }
    finally:
        engine.dispose()


def test_same_tables(reflected):
    assert set(metadata.tables) == set(reflected)
    # 0025 adds phase 6's eight tables, 0039 one (D196), 0041 phase 7's six, 0045 one (D260),
    # 0046 two (D261), 0048 phase 9's three, 0050 two (phase 10 §7.4), 0056 one (§7.9 (f)),
    # 0057 one (§7.11 (c) 3), 0058 one (§7.13 (e), the member's language),
    # 0061 two (§7.18: budget_keep, D331; spending_judgement, D333), 0062 two (§7.23 (f), D355),
    # 0068 one (phase 6 §19 (b″): carried_counterparty, D436),
    # 0070 one (phase 10 §7.41 (a): tenant_iban, D575),
    # 0071 one (phase 10 §7.47 2: account_extra_iban, D635),
    # 0073 one (phase 10 §7.59 4: ai_health, D668),
    # 0074 one (phase 10 §7.55 3: payee_name, D660),
    # 0076 two (phase 11 §9: deduction_candidate, deduction_scan, D678)
    # 0077 four (phase 12 §8: elster_certificate, filer_identity, elster_transmission,
    # elster_confirmation), 0078 one (phase 11 §9: deduction_scan_attempt, D684 amended),
    # 0082 three (phase 12 §11: elster_permission, elster_beleg, elster_beleg_decision)
    # 0085 one (Build 2: mortgage_rate_series)
    # 0086 three (Web Push: push_subscription, push_preference, push_delivery)
    assert len(metadata.tables) == 91


@pytest.mark.parametrize("table", sorted(metadata.tables))
def test_columns_match(reflected, table):
    db_columns, db_pk = reflected[table]
    defined = metadata.tables[table]

    assert [c.name for c in defined.columns] == list(db_columns), "column set or order differs"
    for column in defined.columns:
        db = db_columns[column.name]
        where = f"{table}.{column.name}"
        assert _sql_type(column.type) == _sql_type(db["type"]), where
        assert column.nullable == db["nullable"], where
        # a generated column (SQLAlchemy's Computed) is no default: it is reflected as computed
        assert (column.computed is not None) == bool(db.get("computed")), where
        has_default = column.computed is None and (
            column.server_default is not None or column.identity is not None
        )
        db_has_default = db["default"] is not None or bool(db.get("identity"))
        assert has_default == db_has_default, where
    assert [c.name for c in defined.primary_key.columns] == db_pk
