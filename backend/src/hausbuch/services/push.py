"""Native Web Push subscription, preference, and delivery service (RFC 8291/8292).

Security & privacy rules:
- Never log raw subscription endpoints, p256dh, auth, VAPID private key, or euro amounts.
- Validate push endpoint URLs (https only, no creds, no loopback/private/link-local hosts)
  and resolve DNS IPs before sending via the real urllib transport.
- Perform outbound HTTPS POSTs outside DB transactions in production paths.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import logging
import socket
import ssl
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import Connection, Engine, and_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from hausbuch.db.session import workspace_transaction
from hausbuch.db.tables import push_preference as preference_table
from hausbuch.db.tables import push_subscription as subscription_table
from hausbuch.rules.web_push import (
    DEFAULT_ENABLED_CATEGORIES,
    build_vapid_headers,
    decode_auth_secret,
    decode_p256_public_key_bytes,
    encrypt_web_push_payload,
    endpoint_hash,
    endpoint_host,
    is_blocked_ip,
    resolve_enabled_categories,
    validate_push_endpoint,
)
from hausbuch.schemas.push import (
    PushConfigResponse,
    PushPreferencesPatch,
    PushPreferencesView,
    PushSubscriptionCreate,
    PushSubscriptionView,
    PushTestResult,
)
from hausbuch.services.prices.http import Fetch, ResponseTooLarge, urllib_fetch
from hausbuch.settings import Settings

logger = logging.getLogger("hausbuch.services.push")

PUSH_TIMEOUT_S = 10.0
PUSH_MAX_RESPONSE_BYTES = 16 * 1024
GONE_STATUSES = frozenset({404, 410})
SUCCESS_STATUSES = frozenset({200, 201, 202})


def vapid_configured(settings: Settings) -> bool:
    return bool(settings.vapid_public_key and settings.vapid_private_key and settings.vapid_subject)


def _to_subscription_view(row: Any) -> PushSubscriptionView:
    return PushSubscriptionView(
        id=row.id,
        device_label=row.device_label,
        endpoint_host=endpoint_host(row.endpoint),
        endpoint_hash=endpoint_hash(row.endpoint),
        created_at=row.created_at,
        last_used_at=row.last_used_at,
    )


def get_preferences(conn: Connection, user_id: UUID) -> PushPreferencesView:
    row = conn.execute(
        select(
            preference_table.c.show_amounts,
            preference_table.c.quiet_hours_enabled,
            preference_table.c.quiet_start_hour,
            preference_table.c.quiet_end_hour,
            preference_table.c.enabled_categories,
        ).where(preference_table.c.user_id == user_id)
    ).first()
    if row is None:
        return PushPreferencesView(
            show_amounts=False,
            quiet_hours_enabled=True,
            quiet_start_hour=22,
            quiet_end_hour=7,
            enabled_categories=dict(DEFAULT_ENABLED_CATEGORIES),
        )
    return PushPreferencesView(
        show_amounts=bool(row.show_amounts),
        quiet_hours_enabled=bool(row.quiet_hours_enabled),
        quiet_start_hour=int(row.quiet_start_hour),
        quiet_end_hour=int(row.quiet_end_hour),
        enabled_categories=resolve_enabled_categories(row.enabled_categories),
    )


def list_active_subscriptions(conn: Connection, user_id: UUID) -> list[PushSubscriptionView]:
    rows = conn.execute(
        select(
            subscription_table.c.id,
            subscription_table.c.device_label,
            subscription_table.c.endpoint,
            subscription_table.c.created_at,
            subscription_table.c.last_used_at,
        )
        .where(
            and_(
                subscription_table.c.user_id == user_id,
                subscription_table.c.revoked_at.is_(None),
            )
        )
        .order_by(subscription_table.c.created_at.desc())
    ).all()
    return [_to_subscription_view(row) for row in rows]


def _load_active_subscription_secrets(
    conn: Connection, user_id: UUID
) -> list[tuple[UUID, str, str, str]]:
    rows = conn.execute(
        select(
            subscription_table.c.id,
            subscription_table.c.endpoint,
            subscription_table.c.p256dh,
            subscription_table.c.auth,
        ).where(
            and_(
                subscription_table.c.user_id == user_id,
                subscription_table.c.revoked_at.is_(None),
            )
        )
    ).all()
    return [(row.id, row.endpoint, row.p256dh, row.auth) for row in rows]


def get_push_config(conn: Connection, user_id: UUID, settings: Settings) -> PushConfigResponse:
    configured = vapid_configured(settings)
    return PushConfigResponse(
        configured=configured,
        vapid_public_key=settings.vapid_public_key if configured else None,
        subscriptions=list_active_subscriptions(conn, user_id),
        preferences=get_preferences(conn, user_id),
    )


def register_subscription(
    conn: Connection,
    workspace_id: UUID,
    user_id: UUID,
    body: PushSubscriptionCreate,
    *,
    now: datetime | None = None,
) -> PushSubscriptionView:
    clean_endpoint = validate_push_endpoint(body.endpoint)
    decode_p256_public_key_bytes(body.p256dh)
    decode_auth_secret(body.auth)
    label = body.device_label.strip()[:120]
    ts = now or datetime.now(UTC)

    stmt = (
        pg_insert(subscription_table)
        .values(
            workspace_id=workspace_id,
            user_id=user_id,
            endpoint=clean_endpoint,
            p256dh=body.p256dh,
            auth=body.auth,
            device_label=label,
            created_at=ts,
            revoked_at=None,
        )
        .on_conflict_do_update(
            index_elements=[
                subscription_table.c.workspace_id,
                subscription_table.c.user_id,
                subscription_table.c.endpoint,
            ],
            set_={
                "p256dh": body.p256dh,
                "auth": body.auth,
                "device_label": label,
                "revoked_at": None,
            },
        )
        .returning(
            subscription_table.c.id,
            subscription_table.c.device_label,
            subscription_table.c.endpoint,
            subscription_table.c.created_at,
            subscription_table.c.last_used_at,
        )
    )
    row = conn.execute(stmt).one()
    return _to_subscription_view(row)


def revoke_subscription(
    conn: Connection,
    user_id: UUID,
    subscription_id: UUID,
    *,
    now: datetime | None = None,
) -> bool:
    ts = now or datetime.now(UTC)
    row = conn.execute(
        update(subscription_table)
        .where(
            and_(
                subscription_table.c.id == subscription_id,
                subscription_table.c.user_id == user_id,
                subscription_table.c.revoked_at.is_(None),
            )
        )
        .values(revoked_at=ts)
        .returning(subscription_table.c.id)
    ).scalar_one_or_none()
    return row is not None


def update_preferences(
    conn: Connection,
    workspace_id: UUID,
    user_id: UUID,
    patch: PushPreferencesPatch,
    *,
    now: datetime | None = None,
) -> PushPreferencesView:
    current = get_preferences(conn, user_id)
    show_amounts = current.show_amounts if patch.show_amounts is None else patch.show_amounts
    quiet_enabled = (
        current.quiet_hours_enabled
        if patch.quiet_hours_enabled is None
        else patch.quiet_hours_enabled
    )
    quiet_start = (
        current.quiet_start_hour if patch.quiet_start_hour is None else patch.quiet_start_hour
    )
    quiet_end = current.quiet_end_hour if patch.quiet_end_hour is None else patch.quiet_end_hour

    merged_categories = dict(current.enabled_categories)
    if patch.enabled_categories is not None:
        merged_categories.update(patch.enabled_categories)
    stored_categories = {cat.value: bool(enabled) for cat, enabled in merged_categories.items()}
    ts = now or datetime.now(UTC)

    stmt = (
        pg_insert(preference_table)
        .values(
            workspace_id=workspace_id,
            user_id=user_id,
            show_amounts=show_amounts,
            quiet_hours_enabled=quiet_enabled,
            quiet_start_hour=quiet_start,
            quiet_end_hour=quiet_end,
            enabled_categories=stored_categories,
            updated_at=ts,
        )
        .on_conflict_do_update(
            index_elements=[
                preference_table.c.workspace_id,
                preference_table.c.user_id,
            ],
            set_={
                "show_amounts": show_amounts,
                "quiet_hours_enabled": quiet_enabled,
                "quiet_start_hour": quiet_start,
                "quiet_end_hour": quiet_end,
                "enabled_categories": stored_categories,
                "updated_at": ts,
            },
        )
    )
    conn.execute(stmt)
    return PushPreferencesView(
        show_amounts=show_amounts,
        quiet_hours_enabled=quiet_enabled,
        quiet_start_hour=quiet_start,
        quiet_end_hour=quiet_end,
        enabled_categories=merged_categories,
    )


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    """Connects strictly to a pre-validated IP while verifying TLS SNI/certs against `host`."""

    def __init__(
        self,
        host: str,
        pinned_ip: str,
        *,
        port: int = 443,
        timeout: float = PUSH_TIMEOUT_S,
        context: ssl.SSLContext | None = None,
    ) -> None:
        super().__init__(host=host, port=port, timeout=timeout, context=context)
        self._pinned_ip = pinned_ip

    def connect(self) -> None:
        sock = socket.create_connection(
            (self._pinned_ip, self.port), self.timeout, self.source_address
        )
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except Exception:
            sock.close()
            raise


def _resolve_and_validate_ips(endpoint: str) -> tuple[str, int, str, list[str]]:
    """Resolve hostname once, reject if any IP is blocked, and return target request parts."""
    parts = urlsplit(endpoint)
    host = parts.hostname or ""
    port = parts.port or 443
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("push endpoint host resolution failed") from exc
    if not infos:
        raise ValueError("push endpoint host resolved to no addresses")
    ips: list[str] = []
    for info in infos:
        addr_str = str(info[4][0])
        ip = ipaddress.ip_address(addr_str)
        if is_blocked_ip(ip):
            raise ValueError("push endpoint resolved to a blocked IP address")
        if addr_str not in ips:
            ips.append(addr_str)
    path = parts.path or "/"
    if parts.query:
        path = f"{path}?{parts.query}"
    return host, port, path, ips


def _pinned_https_post(
    endpoint: str,
    headers: dict[str, str],
    timeout: float,
    max_bytes: int,
    body: bytes,
) -> tuple[int, bytes]:
    """Send HTTPS POST pinned to a pre-validated IP (prevents DNS rebinding TOCTOU)."""
    host, port, path, ips = _resolve_and_validate_ips(endpoint)
    context = ssl.create_default_context()
    req_headers = dict(headers)
    req_headers["Host"] = host if port == 443 else f"{host}:{port}"
    last_exc: Exception | None = None
    for pinned_ip in ips:
        conn = _PinnedHTTPSConnection(host, pinned_ip, port=port, timeout=timeout, context=context)
        try:
            conn.request("POST", path, body=body, headers=req_headers)
            response = conn.getresponse()
            answer = response.read(max_bytes + 1)
            if len(answer) > max_bytes:
                raise ResponseTooLarge
            return int(response.status), answer
        except ResponseTooLarge:
            raise
        except OSError as exc:
            last_exc = exc
        finally:
            conn.close()
    assert last_exc is not None
    raise last_exc


def send_web_push(
    endpoint: str,
    p256dh: str,
    auth: str,
    payload_dict: dict[str, Any],
    settings: Settings,
    *,
    fetch: Fetch = urllib_fetch,
) -> tuple[bool, int | None, str | None]:
    """Encrypt and send one Web Push message. Returns `(ok, http_status, error_code)`.

    Never raises for network or HTTP failures and never logs endpoints, keys, or payload text.
    Returns `error_code == "gone"` on HTTP 404/410 so callers can revoke dead subscriptions.
    """
    if not vapid_configured(settings):
        return False, None, "not_configured"
    assert settings.vapid_private_key is not None
    assert settings.vapid_public_key is not None
    assert settings.vapid_subject is not None

    try:
        clean_endpoint = validate_push_endpoint(endpoint)
        plaintext = json.dumps(payload_dict, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
        encrypted = encrypt_web_push_payload(plaintext, p256dh, auth)
        headers = build_vapid_headers(
            clean_endpoint,
            settings.vapid_subject,
            settings.vapid_private_key.get_secret_value(),
            settings.vapid_public_key,
        )
    except ValueError:
        return False, None, "invalid_subscription"

    try:
        if fetch is urllib_fetch:
            status, _body = _pinned_https_post(
                clean_endpoint,
                headers,
                PUSH_TIMEOUT_S,
                PUSH_MAX_RESPONSE_BYTES,
                encrypted,
            )
        else:
            status, _body = fetch(
                clean_endpoint,
                headers,
                PUSH_TIMEOUT_S,
                PUSH_MAX_RESPONSE_BYTES,
                encrypted,
            )
    except ValueError:
        return False, None, "invalid_subscription"
    except ResponseTooLarge:
        return False, None, "response_too_large"
    except Exception as exc:  # noqa: BLE001 - isolate network errors per subscription
        logger.warning("push send failed (%s)", type(exc).__name__)
        return False, None, type(exc).__name__

    if status in SUCCESS_STATUSES:
        return True, status, None
    if status in GONE_STATUSES:
        return False, status, "gone"
    return False, status, f"http_{status}"


def _test_payload() -> dict[str, str]:
    return {
        "title": "Hausbuch",
        "body": "Test-Benachrichtigung angekommen.",
        "url": "/settings#d-setting-push",
        "tag": "hausbuch-test",
    }


def _apply_subscription_outcomes(
    conn: Connection,
    succeeded_ids: list[UUID],
    revoked_ids: list[UUID],
    now: datetime,
) -> None:
    if succeeded_ids:
        conn.execute(
            update(subscription_table)
            .where(subscription_table.c.id.in_(succeeded_ids))
            .values(last_used_at=now)
        )
    if revoked_ids:
        conn.execute(
            update(subscription_table)
            .where(subscription_table.c.id.in_(revoked_ids))
            .values(revoked_at=now)
        )


def _send_test_to_subscriptions(
    subscriptions: list[tuple[UUID, str, str, str]],
    settings: Settings,
    *,
    fetch: Fetch,
) -> tuple[PushTestResult, list[UUID], list[UUID]]:
    payload = _test_payload()
    sent = 0
    failed = 0
    succeeded_ids: list[UUID] = []
    revoked_ids: list[UUID] = []
    for sub_id, endpoint, p256dh, auth in subscriptions:
        ok, _status, error = send_web_push(endpoint, p256dh, auth, payload, settings, fetch=fetch)
        if ok:
            sent += 1
            succeeded_ids.append(sub_id)
        elif error == "gone":
            revoked_ids.append(sub_id)
        else:
            failed += 1
    result = PushTestResult(sent=sent, failed=failed, revoked=len(revoked_ids))
    return result, succeeded_ids, revoked_ids


def send_test_push(
    conn: Connection,
    user_id: UUID,
    settings: Settings,
    *,
    fetch: Fetch = urllib_fetch,
    now: datetime | None = None,
) -> PushTestResult:
    """Send an immediate test push using an existing connection (unit/DB test helper)."""
    subscriptions = _load_active_subscription_secrets(conn, user_id)
    result, succeeded_ids, revoked_ids = _send_test_to_subscriptions(
        subscriptions, settings, fetch=fetch
    )
    _apply_subscription_outcomes(conn, succeeded_ids, revoked_ids, now or datetime.now(UTC))
    return result


def send_test_push_outside_tx(
    engine: Engine,
    workspace_id: UUID,
    user_id: UUID,
    settings: Settings,
    *,
    fetch: Fetch = urllib_fetch,
    now: datetime | None = None,
) -> PushTestResult:
    """Read subscriptions, send HTTPS POSTs outside any DB tx, then persist outcomes."""
    with workspace_transaction(engine, workspace_id) as conn:
        subscriptions = _load_active_subscription_secrets(conn, user_id)
    result, succeeded_ids, revoked_ids = _send_test_to_subscriptions(
        subscriptions, settings, fetch=fetch
    )
    if succeeded_ids or revoked_ids:
        with workspace_transaction(engine, workspace_id) as conn:
            _apply_subscription_outcomes(conn, succeeded_ids, revoked_ids, now or datetime.now(UTC))
    return result
