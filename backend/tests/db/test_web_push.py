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
from hausbuch.rules.web_push import PushCategory, b64url_encode, generate_vapid_keypair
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
