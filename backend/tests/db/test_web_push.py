"""DB and API tests for native Web Push subscriptions, prefs, test send, dedup, quiet hours, RLS."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from api.api_support import FakeResolver
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from db.db_support import APP, OWNER, make_engine
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select, text

from hausbuch.api.app import create_app
from hausbuch.api.auth_context import SESSION_COOKIE, AuthContext
from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import push_delivery as delivery_table
from hausbuch.db.tables import push_subscription as subscription_table
from hausbuch.rules.web_push import (
    PushCategory,
    b64url_encode,
    endpoint_hash,
    generate_vapid_keypair,
)
from hausbuch.schemas.push import PushPreferencesPatch, PushSubscriptionCreate
from hausbuch.services import push as push_service
from hausbuch.services.push_events import (
    PushCandidate,
    deliver_due_pushes,
    queue_candidates_for_workspace,
)
from hausbuch.settings import Settings
from hausbuch.storage import LocalBlobStore

pytestmark = pytest.mark.db


def _subscriber_keys() -> tuple[str, str]:
    priv = ec.generate_private_key(ec.SECP256R1())
    pub_bytes = priv.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
    auth = b"\x11" * 16
    return b64url_encode(pub_bytes), b64url_encode(auth)


def _settings(tmp_path: Path, *, with_vapid: bool = True) -> Settings:
    extra: dict = {}
    if with_vapid:
        pub, priv = generate_vapid_keypair()
        extra = {
            "vapid_public_key": pub,
            "vapid_private_key": SecretStr(priv),
        }
    return Settings(
        database_url="postgresql+psycopg://hausbuch_app@localhost/hausbuch",
        iban_hmac_key=bytes(range(32)),
        session_key=bytes(range(32, 64)),
        rp_id="testserver",
        origin="https://testserver",
        blob_store="local",
        blob_root=tmp_path / "blobs",
        run_worker=False,
        **extra,
    )


def _insert_user(dbname: str, ws_id: UUID, label: str) -> UUID:
    engine = make_engine(dbname, OWNER)
    try:
        with engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.workspace_id', :w, true)"), {"w": str(ws_id)})
            return conn.execute(
                text(
                    "INSERT INTO app_user (workspace_id, email, display_name) "
                    "VALUES (:w, :e, :n) RETURNING id"
                ),
                {"w": ws_id, "e": f"{label}-{uuid4().hex[:8]}@example.test", "n": label},
            ).scalar_one()
    finally:
        engine.dispose()


def _client(engine, tmp_path: Path, settings: Settings, sessions: dict[str, AuthContext]):
    app = create_app(
        settings,
        engine,
        LocalBlobStore(tmp_path / "blobs"),
        FakeResolver(sessions),
    )
    return TestClient(app)


def test_subscription_lifecycle_privacy_and_cross_user_isolation(dbname, workspaces, tmp_path):
    ws_a, ws_b = workspaces
    user_a = _insert_user(dbname, ws_a, "alice")
    user_b = _insert_user(dbname, ws_a, "bob")
    user_c = _insert_user(dbname, ws_b, "carol")
    tok_a, tok_b, tok_c = "a" * 43, "b" * 43, "c" * 43
    sessions = {
        tok_a: AuthContext(workspace_id=ws_a, user_id=user_a, session_id=uuid4(), passkey_id=None),
        tok_b: AuthContext(workspace_id=ws_a, user_id=user_b, session_id=uuid4(), passkey_id=None),
        tok_c: AuthContext(workspace_id=ws_b, user_id=user_c, session_id=uuid4(), passkey_id=None),
    }

    settings = _settings(tmp_path, with_vapid=True)
    engine = make_engine(dbname, APP)
    try:
        client = _client(engine, tmp_path, settings, sessions)
        p256dh, auth = _subscriber_keys()
        endpoint = "https://fcm.googleapis.com/fcm/send/secret-token-123"

        # Defaults: show_amounts=False, quiet_hours_enabled=True, all 11 categories True.
        cfg = client.get("/api/push/config", headers={"Cookie": f"{SESSION_COOKIE}={tok_a}"})
        assert cfg.status_code == 200
        cfg_data = cfg.json()
        assert cfg_data["configured"] is True
        assert cfg_data["vapid_public_key"] == settings.vapid_public_key
        assert cfg_data["subscriptions"] == []
        assert cfg_data["preferences"]["show_amounts"] is False
        assert cfg_data["preferences"]["quiet_hours_enabled"] is True
        assert len(cfg_data["preferences"]["enabled_categories"]) == 11
        assert all(cfg_data["preferences"]["enabled_categories"].values())

        # Register subscription: response never leaks p256dh, auth, or full endpoint token.
        reg = client.post(
            "/api/push/subscriptions",
            headers={"Cookie": f"{SESSION_COOKIE}={tok_a}", "Origin": "https://testserver"},
            json={
                "endpoint": endpoint,
                "p256dh": p256dh,
                "auth": auth,
                "device_label": "iPhone von Alice",
            },
        )
        assert reg.status_code == 201
        sub_data = reg.json()
        assert sub_data["endpoint_host"] == "fcm.googleapis.com"
        assert sub_data["endpoint_hash"] == endpoint_hash(endpoint)
        assert sub_data["device_label"] == "iPhone von Alice"
        assert "p256dh" not in sub_data
        assert "auth" not in sub_data
        assert "secret-token-123" not in json.dumps(sub_data)
        sub_id = sub_data["id"]

        # Upserting same endpoint keeps the same id and updates label.
        reg2 = client.post(
            "/api/push/subscriptions",
            headers={"Cookie": f"{SESSION_COOKIE}={tok_a}", "Origin": "https://testserver"},
            json={
                "endpoint": endpoint,
                "p256dh": p256dh,
                "auth": auth,
                "device_label": "iPhone Neu",
            },
        )
        assert reg2.status_code == 201
        assert reg2.json()["id"] == sub_id
        assert reg2.json()["device_label"] == "iPhone Neu"

        # Invalid endpoint (SSRF) rejected with 422.
        bad = client.post(
            "/api/push/subscriptions",
            headers={"Cookie": f"{SESSION_COOKIE}={tok_a}", "Origin": "https://testserver"},
            json={"endpoint": "https://127.0.0.1/push", "p256dh": p256dh, "auth": auth},
        )
        assert bad.status_code == 422

        # Cross-user revoke in same workspace -> 404.
        cross_user = client.delete(
            f"/api/push/subscriptions/{sub_id}",
            headers={"Cookie": f"{SESSION_COOKIE}={tok_b}", "Origin": "https://testserver"},
        )
        assert cross_user.status_code == 404

        # Cross-workspace isolation -> Carol sees 0 subscriptions and cannot delete Alice's.
        cfg_c = client.get("/api/push/config", headers={"Cookie": f"{SESSION_COOKIE}={tok_c}"})
        assert cfg_c.status_code == 200
        assert cfg_c.json()["subscriptions"] == []
        cross_ws = client.delete(
            f"/api/push/subscriptions/{sub_id}",
            headers={"Cookie": f"{SESSION_COOKIE}={tok_c}", "Origin": "https://testserver"},
        )
        assert cross_ws.status_code == 404

        # Patch preferences persists across reads and only updates requested fields.
        patch = client.patch(
            "/api/push/preferences",
            headers={"Cookie": f"{SESSION_COOKIE}={tok_a}", "Origin": "https://testserver"},
            json={
                "show_amounts": True,
                "enabled_categories": {"mortgage_rate_move": False},
            },
        )
        assert patch.status_code == 200
        pdata = patch.json()
        assert pdata["show_amounts"] is True
        assert pdata["quiet_hours_enabled"] is True
        assert pdata["enabled_categories"]["mortgage_rate_move"] is False
        assert pdata["enabled_categories"]["inbox_items"] is True

        # Owner can delete own subscription.
        delete_ok = client.delete(
            f"/api/push/subscriptions/{sub_id}",
            headers={"Cookie": f"{SESSION_COOKIE}={tok_a}", "Origin": "https://testserver"},
        )
        assert delete_ok.status_code == 204
    finally:
        engine.dispose()


def test_send_test_push_encryption_auto_revoke_and_unconfigured(dbname, workspaces, tmp_path):
    ws_a, _ = workspaces
    user_a = _insert_user(dbname, ws_a, "alice-test")
    tok_a = "t" * 43
    sessions = {
        tok_a: AuthContext(workspace_id=ws_a, user_id=user_a, session_id=uuid4(), passkey_id=None)
    }

    engine = make_engine(dbname, APP)
    try:
        # Unconfigured server returns 503 with push.not_configured.
        client_off = _client(engine, tmp_path, _settings(tmp_path, with_vapid=False), sessions)
        res_off = client_off.post(
            "/api/push/test",
            headers={"Cookie": f"{SESSION_COOKIE}={tok_a}", "Origin": "https://testserver"},
        )
        assert res_off.status_code == 503
        assert res_off.json()["code"] == "push.not_configured"

        # Configured server sends encrypted payload and auto-revokes 410 subscriptions.
        settings_on = _settings(tmp_path, with_vapid=True)
        p256dh, auth = _subscriber_keys()
        with workspace_transaction(engine, ws_a) as conn:
            ok_sub = push_service.register_subscription(
                conn,
                ws_a,
                user_a,
                PushSubscriptionCreate(
                    endpoint="https://fcm.googleapis.com/fcm/send/ok-device",
                    p256dh=p256dh,
                    auth=auth,
                    device_label="Active Phone",
                ),
            )
            gone_sub = push_service.register_subscription(
                conn,
                ws_a,
                user_a,
                PushSubscriptionCreate(
                    endpoint="https://web.push.apple.com/gone-device",
                    p256dh=p256dh,
                    auth=auth,
                    device_label="Old Phone",
                ),
            )

        captured: list[tuple[str, dict[str, str], bytes]] = []

        def fake_fetch(url, headers, timeout, max_bytes, body=None):
            captured.append((url, headers, body))
            if "gone-device" in url:
                return 410, b""
            return 201, b""

        with workspace_transaction(engine, ws_a) as conn:
            res = push_service.send_test_push(conn, user_a, settings_on, fetch=fake_fetch)
            assert res.sent == 1
            assert res.failed == 0
            assert res.revoked == 1
            rows = {
                row.id: row
                for row in conn.execute(
                    select(
                        subscription_table.c.id,
                        subscription_table.c.last_used_at,
                        subscription_table.c.revoked_at,
                    )
                ).all()
            }
            assert rows[ok_sub.id].last_used_at is not None
            assert rows[ok_sub.id].revoked_at is None
            assert rows[gone_sub.id].revoked_at is not None

        assert len(captured) == 2
        for _url, hdrs, body in captured:
            assert hdrs["Content-Encoding"] == "aes128gcm"
            assert hdrs["Authorization"].startswith("vapid t=")
            assert isinstance(body, bytes) and len(body) > 86
    finally:
        engine.dispose()


def test_queue_dedup_quiet_hours_and_privacy_copy(dbname, fresh_workspaces, tmp_path):
    ws_a, ws_b = fresh_workspaces
    user_a = _insert_user(dbname, ws_a, "private-user")
    user_b = _insert_user(dbname, ws_a, "amounts-user")
    user_c = _insert_user(dbname, ws_b, "other-ws-user")
    settings = _settings(tmp_path, with_vapid=True)
    engine = make_engine(dbname, APP)
    try:
        p256dh, auth = _subscriber_keys()
        with workspace_transaction(engine, ws_a) as conn:
            push_service.register_subscription(
                conn,
                ws_a,
                user_a,
                PushSubscriptionCreate(
                    endpoint="https://fcm.googleapis.com/fcm/send/user-a",
                    p256dh=p256dh,
                    auth=auth,
                    device_label="A",
                ),
            )
            push_service.register_subscription(
                conn,
                ws_a,
                user_b,
                PushSubscriptionCreate(
                    endpoint="https://fcm.googleapis.com/fcm/send/user-b",
                    p256dh=p256dh,
                    auth=auth,
                    device_label="B",
                ),
            )
            push_service.update_preferences(
                conn,
                ws_a,
                user_b,
                PushPreferencesPatch(show_amounts=True, quiet_hours_enabled=False),
            )
        with workspace_transaction(engine, ws_b) as conn:
            push_service.register_subscription(
                conn,
                ws_b,
                user_c,
                PushSubscriptionCreate(
                    endpoint="https://fcm.googleapis.com/fcm/send/user-c",
                    p256dh=p256dh,
                    auth=auth,
                    device_label="C",
                ),
            )

        candidate = PushCandidate(
            category=PushCategory.SALARY_AND_RENT,
            dedup_key="salary:2026-12-20:abc",
            title_private="Gehalt eingegangen",
            body_private="Ein neuer Gehaltseingang wurde verbucht.",
            title_amounts="Gehalt eingegangen",
            body_amounts="Gehalt über 4.200,00 € verbucht.",
            url="/household",
        )
        # 23:30 Europe/Berlin (22:30 UTC): user_a waits until 07:00 Berlin (06:00 UTC);
        # user_b has quiet hours off -> delivers immediately.
        late = datetime(2026, 12, 20, 22, 30, tzinfo=UTC)
        today = date(2026, 12, 20)

        with workspace_transaction(engine, ws_a) as conn:
            assert (
                queue_candidates_for_workspace(conn, ws_a, today, late, candidates=[candidate]) == 2
            )
            # Re-running with same candidate inserts 0 duplicates.
            assert (
                queue_candidates_for_workspace(conn, ws_a, today, late, candidates=[candidate]) == 0
            )
            rows = conn.execute(
                select(
                    delivery_table.c.user_id,
                    delivery_table.c.deliver_after,
                    delivery_table.c.body_private,
                    delivery_table.c.body_amounts,
                )
            ).all()
            by_user = {r.user_id: r for r in rows}
            assert "€" not in by_user[user_a].body_private
            assert by_user[user_a].deliver_after == datetime(2026, 12, 21, 6, 0, tzinfo=UTC)
            assert by_user[user_b].deliver_after == late

        sent_urls: list[str] = []

        def fake_fetch(url, headers, timeout, max_bytes, body=None):
            sent_urls.append(url)
            return 201, b""

        # Spy on send_web_push to assert privacy-safe vs amounts-enabled copy verbatim.
        captured_payloads: dict[str, dict] = {}
        orig_send = push_service.send_web_push
        from hausbuch.services import push_events as pe

        def spy_send(endpoint, p256dh, auth, payload_dict, st, *, fetch=fake_fetch):
            captured_payloads[endpoint] = payload_dict
            return orig_send(endpoint, p256dh, auth, payload_dict, st, fetch=fetch)

        pe.send_web_push = spy_send
        try:
            # At 22:30 UTC only user_b is due (show_amounts=True); user_a waits for 07:00 Berlin.
            dispatch1 = deliver_due_pushes(
                engine, settings, now=late, workspace_ids=[ws_a, ws_b], fetch=fake_fetch
            )
            assert dispatch1.sent == 1
            assert sent_urls == ["https://fcm.googleapis.com/fcm/send/user-b"]
            assert (
                "4.200,00 €"
                in captured_payloads["https://fcm.googleapis.com/fcm/send/user-b"]["body"]
            )

            # RLS isolates ws_b from ws_a's delivery rows.
            with workspace_transaction(engine, ws_b) as conn:
                assert conn.execute(select(delivery_table.c.id)).all() == []
                # All 11 detectors run cleanly against an empty workspace.
                assert isinstance(pe.collect_workspace_push_candidates(conn, today, late), list)

            morning = datetime(2026, 12, 21, 6, 0, tzinfo=UTC)
            dispatch2 = deliver_due_pushes(
                engine, settings, now=morning, workspace_ids=[ws_a, ws_b], fetch=fake_fetch
            )
            assert dispatch2.sent == 1
            assert (
                "€" not in captured_payloads["https://fcm.googleapis.com/fcm/send/user-a"]["body"]
            )
        finally:
            pe.send_web_push = orig_send
    finally:
        engine.dispose()


def test_detectors_budget_want_visibility_dedup_and_url_check(
    dbname, fresh_workspaces, monkeypatch
):
    from datetime import timedelta
    from decimal import Decimal
    from types import SimpleNamespace

    from psycopg import errors as pg_errors

    from hausbuch.schemas.allocation import AllocationCategory
    from hausbuch.schemas.budget import BudgetJudgement, BudgetJudgementWord
    from hausbuch.schemas.health import InvestBudgetStatus
    from hausbuch.schemas.household import BudgetClass, HouseholdGroup
    from hausbuch.schemas.performance import FlatRateVerdict
    from hausbuch.schemas.reminders import Reminder, ReminderKind, ReminderScope
    from hausbuch.services import push_events as pe

    ws_a, _ = fresh_workspaces
    user_a = _insert_user(dbname, ws_a, "detector-user")
    today = date(2026, 12, 20)
    now = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    engine = make_engine(dbname, APP)
    try:
        # 1. DB CHECK constraint blocks backslash, whitespace, and control chars in url.
        for bad_url in (
            "/\\evil.com",
            "/foo bar",
            "/foo\nbar",
            "//evil.com",
            "https://evil.com",
        ):
            with pytest.raises(Exception) as exc_info, workspace_transaction(engine, ws_a) as conn:
                conn.execute(
                    text(
                        "INSERT INTO push_delivery ("
                        "workspace_id, user_id, category, dedup_key, "
                        "title_private, body_private, title_amounts, body_amounts, "
                        "url, status, deliver_after"
                        ") VALUES ("
                        ":w, :u, 'inbox_items', :k, 't', 'b', 't', 'b', :url, 'pending', :dt"
                        ")"
                    ),
                    {"w": ws_a, "u": user_a, "k": f"bad:{uuid4()}", "url": bad_url, "dt": now},
                )
            assert isinstance(exc_info.value.orig, pg_errors.CheckViolation), bad_url

        # 2. _detect_budget_crossed uses BudgetClass.WANT and emits privacy-safe copy.
        fake_view = SimpleNamespace(
            month="2026-12",
            judgement=[
                BudgetJudgement(
                    key=AllocationCategory.HH_DINING,
                    group=HouseholdGroup.GROCERIES,
                    budget_class=BudgetClass.WANT,
                    budget=Decimal("100.00"),
                    spent=Decimal("145.50"),
                    left=Decimal("-45.50"),
                    word=BudgetJudgementWord.OVER,
                    over=Decimal("45.50"),
                )
            ],
        )
        monkeypatch.setattr(pe.fixed_budget, "fixed_budget", lambda conn, d: fake_view)
        with workspace_transaction(engine, ws_a) as conn:
            budget_cands = pe._detect_budget_crossed(conn, today)
        assert len(budget_cands) == 1
        assert budget_cands[0].category is PushCategory.BUDGET_CROSSED
        assert "€" not in budget_cands[0].body_private
        assert "45,50 €" in budget_cands[0].body_amounts

        # 3. _detect_invest_budget_ready triggers on CARD_SETTLED when remaining > 0.
        fake_health_view = SimpleNamespace(
            invest_budget=SimpleNamespace(
                status=InvestBudgetStatus.CARD_SETTLED,
                remaining=Decimal("300.00"),
            )
        )
        monkeypatch.setattr(pe.health, "health_months", lambda conn, a, b, d: [fake_health_view])
        with workspace_transaction(engine, ws_a) as conn:
            invest_cands = pe._detect_invest_budget_ready(conn, today)
        assert len(invest_cands) == 1
        assert invest_cands[0].dedup_key == "invest_budget:2026-12"
        assert "€" not in invest_cands[0].body_private
        assert "300,00 €" in invest_cands[0].body_amounts

        # 4. Future reminders (visible_from > today) emit 0 candidates.
        rem_scope_id = uuid4()
        future_due = today + timedelta(days=10)
        future_reminder = Reminder(
            id=f"{ReminderKind.SYNC_STALE.value}:{rem_scope_id}:{future_due.isoformat()}",
            kind=ReminderKind.SYNC_STALE,
            scope=ReminderScope.ACCOUNT,
            scope_id=rem_scope_id,
            due_on=future_due,
            visible_from=today + timedelta(days=3),
            severity="info",
            cleared_by="auto",
            label_code="sync.stale",
        )
        monkeypatch.setattr(pe.reminders, "list_reminders", lambda conn, d: [future_reminder])
        monkeypatch.setattr(pe.review, "inbox", lambda conn, today, now: [])
        monkeypatch.setattr(pe.health, "health_months", lambda conn, a, b, d: [])
        monkeypatch.setattr(
            pe.fixed_budget, "fixed_budget", lambda conn, d: SimpleNamespace(judgement=None)
        )
        monkeypatch.setattr(pe.goal, "goal", lambda conn, d: SimpleNamespace(goal_path=None))
        monkeypatch.setattr(
            pe.holdings, "crypto_holdings", lambda conn, on, today: SimpleNamespace(coins=[])
        )
        monkeypatch.setattr(
            pe.deductions, "deduction_overview", lambda conn, yr, today: SimpleNamespace(groups=[])
        )
        monkeypatch.setattr(pe.properties, "list_properties", lambda conn: [])
        with workspace_transaction(engine, ws_a) as conn:
            assert pe.collect_workspace_push_candidates(conn, today, now) == []

        # 5. flat_rate_shortfall ignores verdict=NONE even with rise=5.00, fires on RAISE.
        prop_id = uuid4()
        t_none = SimpleNamespace(
            tenancy_id=uuid4(),
            pauschale=Decimal("100.00"),
            rise=Decimal("5.00"),
            verdict=FlatRateVerdict.NONE,
        )
        t_raise = SimpleNamespace(
            tenancy_id=uuid4(),
            pauschale=Decimal("100.00"),
            rise=Decimal("15.00"),
            verdict=FlatRateVerdict.RAISE,
        )
        monkeypatch.setattr(
            pe.properties, "list_properties", lambda conn: [SimpleNamespace(id=prop_id)]
        )
        monkeypatch.setattr(
            pe.performance,
            "property_flat_rate_check",
            lambda conn, pid, today: SimpleNamespace(plans=[], tenancies=[t_none, t_raise]),
        )
        with workspace_transaction(engine, ws_a) as conn:
            flat_cands = pe._detect_flat_rate_shortfall(conn, today)
        assert len(flat_cands) == 1
        assert flat_cands[0].dedup_key == f"flat_rate:{t_raise.tenancy_id}:100.00"

        # 6. Persistent alert dedup keys emit per item (resolving 1 never re-pings the rest).
        rem1_id = uuid4()
        rem2_id = uuid4()
        r1 = Reminder(
            id=f"{ReminderKind.SYNC_STALE.value}:{rem1_id}:{today.isoformat()}",
            kind=ReminderKind.SYNC_STALE,
            scope=ReminderScope.ACCOUNT,
            scope_id=rem1_id,
            due_on=today,
            visible_from=today,
            severity="info",
            cleared_by="auto",
            label_code="sync.stale",
        )
        r2 = Reminder(
            id=f"{ReminderKind.STATEMENT_DUE.value}:{rem2_id}:{today.isoformat()}",
            kind=ReminderKind.STATEMENT_DUE,
            scope=ReminderScope.ACCOUNT,
            scope_id=rem2_id,
            due_on=today,
            visible_from=today,
            severity="action",
            cleared_by="auto",
            label_code="statement.due",
        )
        assert [c.dedup_key for c in pe._detect_bank_sync_and_statements([r1, r2])] == [
            f"bank:{r1.id}",
            f"bank:{r2.id}",
        ]
        assert [c.dedup_key for c in pe._detect_bank_sync_and_statements([r2])] == [f"bank:{r2.id}"]

        # 7. Per-tx salary dedup: aging out tx1 does not re-notify tx2.
        owner_engine = make_engine(dbname, OWNER)
        try:
            with owner_engine.begin() as oconn:
                oconn.execute(
                    text("SELECT set_config('app.workspace_id', :w, true)"), {"w": str(ws_a)}
                )
                acc_id = oconn.execute(
                    text(
                        "INSERT INTO account ("
                        "workspace_id, label, bank, iban_masked, iban_hmac, "
                        "opening_balance, opening_balance_on, kind, purpose"
                        ") VALUES ("
                        ":w, 'Giro', 'DKB', 'DE89 **** 0130', :ih, "
                        "0.00, '2026-01-01', 'bank_current', 'private'"
                        ") RETURNING id"
                    ),
                    {"w": ws_a, "ih": b"\x99" * 32},
                ).scalar_one()
                doc_sha = b"\xaa" * 32
                oconn.execute(
                    text(
                        "INSERT INTO document_file "
                        "(workspace_id, sha256, size_bytes, media_type, storage_key) "
                        "VALUES (:w, :s, 10, 'application/xml', :k)"
                    ),
                    {"w": ws_a, "s": doc_sha, "k": f"{ws_a}/sha256/{doc_sha.hex()}"},
                )
                doc_id = oconn.execute(
                    text(
                        "INSERT INTO document (workspace_id, file_sha256, source) "
                        "VALUES (:w, :s, 'upload') RETURNING id"
                    ),
                    {"w": ws_a, "s": doc_sha},
                ).scalar_one()
                imp_id = oconn.execute(
                    text(
                        "INSERT INTO statement_import "
                        "(workspace_id, account_id, document_id, format, status) "
                        "VALUES (:w, :a, :doc, 'camt', 'imported') RETURNING id"
                    ),
                    {"w": ws_a, "a": acc_id, "doc": doc_id},
                ).scalar_one()
                tx1 = oconn.execute(
                    text(
                        "INSERT INTO transaction "
                        "(workspace_id, account_id, import_id, line_hash, booking_date, amount) "
                        "VALUES (:w, :a, :i, :h, :d, 3000.00) RETURNING id"
                    ),
                    {
                        "w": ws_a,
                        "a": acc_id,
                        "i": imp_id,
                        "h": b"\x01" * 32,
                        "d": today - timedelta(days=2),
                    },
                ).scalar_one()
                tx2 = oconn.execute(
                    text(
                        "INSERT INTO transaction "
                        "(workspace_id, account_id, import_id, line_hash, booking_date, amount) "
                        "VALUES (:w, :a, :i, :h, :d, 500.00) RETURNING id"
                    ),
                    {"w": ws_a, "a": acc_id, "i": imp_id, "h": b"\x02" * 32, "d": today},
                ).scalar_one()
                for tx_id, amt in ((tx1, "3000.00"), (tx2, "500.00")):
                    oconn.execute(
                        text(
                            "INSERT INTO allocation "
                            "(workspace_id, transaction_id, amount, category, "
                            "method, confidence, status, confirmed_at, confirmed_by) "
                            "VALUES (:w, :t, :amt, 'hh_salary', 'user', 1.000, 'confirmed', "
                            ":dt, :u)"
                        ),
                        {"w": ws_a, "t": tx_id, "amt": amt, "dt": now, "u": user_a},
                    )
        finally:
            owner_engine.dispose()

        p256dh, auth = _subscriber_keys()
        with workspace_transaction(engine, ws_a) as conn:
            push_service.register_subscription(
                conn,
                ws_a,
                user_a,
                PushSubscriptionCreate(
                    endpoint="https://fcm.googleapis.com/fcm/send/dedup-sub",
                    p256dh=p256dh,
                    auth=auth,
                    device_label="D",
                ),
            )
            day0 = pe._detect_salary_and_rent(conn, [], today)
            assert {c.dedup_key for c in day0} == {f"salary:{tx1}", f"salary:{tx2}"}
            assert pe.queue_candidates_for_workspace(conn, ws_a, today, now, candidates=day0) == 2
            day1 = pe._detect_salary_and_rent(conn, [], today + timedelta(days=1))
            assert [c.dedup_key for c in day1] == [f"salary:{tx2}"]
            assert (
                pe.queue_candidates_for_workspace(
                    conn, ws_a, today + timedelta(days=1), now + timedelta(days=1), candidates=day1
                )
                == 0
            )
    finally:
        engine.dispose()


def test_salary_push_detects_wage_replacement_benefits(dbname, fresh_workspaces) -> None:
    """Confirmed `hh_wage_replacement` (Elterngeld, Mutterschaftsgeld, Krankengeld) triggers a
    SALARY_AND_RENT push with distinct Lohnersatz copy."""
    from hausbuch.services import push_events as pe

    ws_a, _ = fresh_workspaces
    user_a = _insert_user(dbname, ws_a, "push-lohnersatz")
    today = date(2026, 12, 30)
    now = datetime(2026, 12, 30, 10, 0, tzinfo=UTC)
    engine = make_engine(dbname, APP)
    try:
        owner_engine = make_engine(dbname, OWNER)
        try:
            with owner_engine.begin() as oconn:
                oconn.execute(
                    text("SELECT set_config('app.workspace_id', :w, true)"), {"w": str(ws_a)}
                )
                acc_id = oconn.execute(
                    text(
                        "INSERT INTO account ("
                        "workspace_id, label, bank, iban_masked, iban_hmac, "
                        "opening_balance, opening_balance_on, kind, purpose"
                        ") VALUES ("
                        ":w, 'Giro', 'DKB', 'DE89 **** 0131', :ih, "
                        "0.00, '2026-01-01', 'bank_current', 'private'"
                        ") RETURNING id"
                    ),
                    {"w": ws_a, "ih": b"\x98" * 32},
                ).scalar_one()
                doc_sha = b"\xab" * 32
                oconn.execute(
                    text(
                        "INSERT INTO document_file "
                        "(workspace_id, sha256, size_bytes, media_type, storage_key) "
                        "VALUES (:w, :s, 10, 'application/xml', :k)"
                    ),
                    {"w": ws_a, "s": doc_sha, "k": f"{ws_a}/sha256/{doc_sha.hex()}"},
                )
                doc_id = oconn.execute(
                    text(
                        "INSERT INTO document (workspace_id, file_sha256, source) "
                        "VALUES (:w, :s, 'upload') RETURNING id"
                    ),
                    {"w": ws_a, "s": doc_sha},
                ).scalar_one()
                imp_id = oconn.execute(
                    text(
                        "INSERT INTO statement_import "
                        "(workspace_id, account_id, document_id, format, status) "
                        "VALUES (:w, :a, :doc, 'camt', 'imported') RETURNING id"
                    ),
                    {"w": ws_a, "a": acc_id, "doc": doc_id},
                ).scalar_one()
                tx_id = oconn.execute(
                    text(
                        "INSERT INTO transaction "
                        "(workspace_id, account_id, import_id, line_hash, booking_date, amount) "
                        "VALUES (:w, :a, :i, :h, :d, 1335.48) RETURNING id"
                    ),
                    {"w": ws_a, "a": acc_id, "i": imp_id, "h": b"\x09" * 32, "d": today},
                ).scalar_one()
                oconn.execute(
                    text(
                        "INSERT INTO allocation "
                        "(workspace_id, transaction_id, amount, category, "
                        "method, confidence, status, confirmed_at, confirmed_by) "
                        "VALUES (:w, :t, 1335.48, 'hh_wage_replacement', 'user', 1.000, "
                        "'confirmed', :dt, :u)"
                    ),
                    {"w": ws_a, "t": tx_id, "dt": now, "u": user_a},
                )
        finally:
            owner_engine.dispose()

        with workspace_transaction(engine, ws_a) as conn:
            found = pe._detect_salary_and_rent(conn, [], today)
            assert len(found) == 1
            c = found[0]
            assert c.category is PushCategory.SALARY_AND_RENT
            assert c.dedup_key == f"salary:{tx_id}"
            assert c.title_private == "Lohnersatz eingegangen"
            assert c.body_amounts == "Lohnersatz über 1.335,48 € verbucht."
    finally:
        engine.dispose()
