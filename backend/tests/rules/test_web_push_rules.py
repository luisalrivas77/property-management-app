"""Unit tests for pure Web Push rules, RFC 8291 Appendix A vector, VAPID JWT, SSRF, quiet hours."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature
from pydantic import SecretStr

from hausbuch.rules.web_push import (
    ALL_PUSH_CATEGORIES,
    DEFAULT_ENABLED_CATEGORIES,
    PushCategory,
    b64url_decode,
    build_vapid_headers,
    compute_deliver_after,
    decode_p256_private_key,
    decode_p256_public_key_bytes,
    encrypt_web_push_payload,
    endpoint_host,
    generate_vapid_keypair,
    next_morning_digest_at,
    resolve_enabled_categories,
    validate_push_endpoint,
)
from hausbuch.settings import Settings, SettingsError

BERLIN = ZoneInfo("Europe/Berlin")


def _base_settings(**overrides) -> Settings:
    values = {
        "database_url": "postgresql+psycopg://hausbuch_app@localhost/hausbuch",
        "iban_hmac_key": bytes(range(32)),
        "session_key": bytes(range(32, 64)),
        "rp_id": "hausbuch.example",
        "origin": "https://hausbuch.example",
        "blob_store": "local",
        "blob_root": Path("/tmp"),
    } | overrides
    return Settings(**values)


def test_rfc8291_appendix_a_exact_vector():
    """Verify byte-for-byte compliance with RFC 8291 Appendix A (aes128gcm content coding)."""
    plaintext = b"When I grow up, I want to be a watermelon"
    auth_b64 = "BTBZMqHH6r4Tts7J_aSIgg"
    salt = b64url_decode("DGv6ra1nlYgDCS1FRnbzlw")
    ua_public_b64 = (
        "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
    )
    as_private = decode_p256_private_key("yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw")
    as_public = b64url_decode(
        "BP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIgDll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A8"
    )
    expected_ciphertext = b64url_decode(
        "8pfeW0KbunFT06SuDKoJH9Ql87S1QUrdirN6GcG7sFz1y1sqLgVi1VhjVkHsUoEsbI_0LpXMuGvnzQ"
    )

    body = encrypt_web_push_payload(
        plaintext,
        ua_public_b64,
        auth_b64,
        salt=salt,
        local_private_key=as_private,
    )

    # Header: salt (16) || rs=4096 (4) || idlen=65 (1) || as_public (65) = 86 bytes
    assert len(body) == 86 + len(expected_ciphertext)
    assert body[:16] == salt
    assert body[16:20] == (4096).to_bytes(4, "big")
    assert body[20] == 65
    assert body[21:86] == as_public
    assert body[86:] == expected_ciphertext


def test_vapid_keypair_generation_and_es256_jwt_verification():
    pub_b64, priv_b64 = generate_vapid_keypair()
    pub_raw = decode_p256_public_key_bytes(pub_b64)
    assert len(pub_raw) == 65 and pub_raw[0] == 0x04

    headers = build_vapid_headers(
        "https://fcm.googleapis.com/fcm/send/abc123",
        "https://hausbuch.example",
        priv_b64,
        pub_b64,
        now_ts=1766000000,
        ttl_s=3600,
    )
    assert headers["Content-Encoding"] == "aes128gcm"
    assert headers["Content-Type"] == "application/octet-stream"
    assert headers["TTL"] == "3600"
    assert headers["Urgency"] == "high"
    with pytest.raises(ValueError, match="urgency"):
        build_vapid_headers(
            "https://fcm.googleapis.com/fcm/send/abc123",
            "https://hausbuch.example",
            priv_b64,
            pub_b64,
            urgency="urgent",
        )
    auth_header = headers["Authorization"]
    assert auth_header.startswith("vapid t=")
    token_part, key_part = auth_header[len("vapid t=") :].split(", k=")
    assert key_part == pub_b64

    header_b64, claims_b64, sig_b64 = token_part.split(".")
    jwt_header = json.loads(b64url_decode(header_b64))
    jwt_claims = json.loads(b64url_decode(claims_b64))
    assert jwt_header == {"typ": "JWT", "alg": "ES256"}
    assert jwt_claims == {
        "aud": "https://fcm.googleapis.com",
        "exp": 1766003600,
        "sub": "https://hausbuch.example",
    }

    raw_sig = b64url_decode(sig_b64)
    assert len(raw_sig) == 64
    r = int.from_bytes(raw_sig[:32], "big")
    s = int.from_bytes(raw_sig[32:], "big")
    der_sig = encode_dss_signature(r, s)
    pub_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), pub_raw)
    pub_key.verify(der_sig, f"{header_b64}.{claims_b64}".encode("ascii"), ec.ECDSA(hashes.SHA256()))


def test_vapid_settings_validation():
    pub_b64, priv_b64 = generate_vapid_keypair()
    other_pub, _ = generate_vapid_keypair()

    # Unset is valid (feature off).
    off = _base_settings()
    assert off.vapid_public_key is None
    assert off.vapid_private_key is None

    # Valid pair defaults subject to https://<rp_id> and hides private key from repr.
    on = _base_settings(vapid_public_key=pub_b64, vapid_private_key=SecretStr(priv_b64))
    assert on.vapid_subject == "https://hausbuch.example"
    assert priv_b64 not in repr(on)

    # Half-configured fails.
    with pytest.raises(SettingsError):
        _base_settings(vapid_public_key=pub_b64)
    with pytest.raises(SettingsError):
        _base_settings(vapid_private_key=SecretStr(priv_b64))

    # Mismatched pair fails.
    with pytest.raises(SettingsError):
        _base_settings(vapid_public_key=other_pub, vapid_private_key=SecretStr(priv_b64))

    # Invalid subject scheme fails.
    with pytest.raises(SettingsError):
        _base_settings(
            vapid_public_key=pub_b64,
            vapid_private_key=SecretStr(priv_b64),
            vapid_subject="http://hausbuch.example",
        )


@pytest.mark.parametrize(
    "url",
    [
        "https://fcm.googleapis.com/fcm/send/example-token",
        "https://web.push.apple.com/QABCD12345",
        "https://updates.push.services.mozilla.com/wpush/v2/abc",
    ],
)
def test_validate_push_endpoint_accepts_public_https(url):
    assert validate_push_endpoint(url) == url
    assert endpoint_host(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://fcm.googleapis.com/fcm/send/abc",
        "https://localhost/push",
        "https://service.local/push",
        "https://metadata.internal/push",
        "https://127.0.0.1/push",
        "https://[::1]/push",
        "https://[::ffff:127.0.0.1]/push",
        "https://169.254.169.254/latest/meta-data",
        "https://10.0.0.1/push",
        "https://192.168.1.5/push",
        "https://172.16.0.10/push",
        "https://100.64.0.1/push",
        "https://[::ffff:100.64.0.1]/push",
        "https://[64:ff9b::127.0.0.1]/push",
        "https://fcm.googleapis.com:8443/fcm/send/abc",
        "https://user:pass@fcm.googleapis.com/push",
        "https://fcm.googleapis.com/" + "a" * 2048,
        "",
    ],
)
def test_validate_push_endpoint_blocks_unsafe_targets(url):
    with pytest.raises(ValueError):
        validate_push_endpoint(url)


def test_compute_deliver_after_quiet_hours_berlin():
    # 23:30 Berlin (CET, UTC+1) -> next day 07:00 Berlin = 06:00 UTC
    late = datetime(2026, 12, 20, 22, 30, tzinfo=UTC)  # 23:30 Berlin
    assert compute_deliver_after(late, quiet_hours_enabled=True, tz=BERLIN) == datetime(
        2026, 12, 21, 6, 0, tzinfo=UTC
    )

    # 03:00 Berlin -> same day 07:00 Berlin = 06:00 UTC
    early = datetime(2026, 12, 21, 2, 0, tzinfo=UTC)  # 03:00 Berlin
    assert compute_deliver_after(early, quiet_hours_enabled=True, tz=BERLIN) == datetime(
        2026, 12, 21, 6, 0, tzinfo=UTC
    )

    # 10:00 Berlin -> immediate
    daytime = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)  # 10:00 Berlin
    assert compute_deliver_after(daytime, quiet_hours_enabled=True, tz=BERLIN) == daytime

    # Quiet hours disabled -> immediate even at 23:30 Berlin
    assert compute_deliver_after(late, quiet_hours_enabled=False, tz=BERLIN) == late

    # Morning digest targets 08:00 Berlin = 07:00 UTC
    assert next_morning_digest_at(early, hour=8, tz=BERLIN) == datetime(
        2026, 12, 21, 7, 0, tzinfo=UTC
    )


def test_pinned_https_post_blocks_private_dns_without_connecting(monkeypatch):
    import socket

    from hausbuch.services import push as push_service

    called = False

    def fake_getaddrinfo(host, port, type=0):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("100.64.0.1", port))]

    def fake_connect(*args, **kwargs):
        nonlocal called
        called = True
        raise AssertionError("must not connect to blocked IP")

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)
    monkeypatch.setattr(socket, "create_connection", fake_connect)

    pub, priv = generate_vapid_keypair()
    st = _base_settings(vapid_public_key=pub, vapid_private_key=SecretStr(priv))
    p256dh = (
        "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
    )
    ok, status, err = push_service.send_web_push(
        "https://push.example.com/sub/1",
        p256dh,
        "BTBZMqHH6r4Tts7J_aSIgg",
        {"title": "t", "body": "b", "url": "/"},
        st,
    )
    assert ok is False
    assert status is None
    assert err == "invalid_subscription"
    assert called is False


def test_categories_default_and_resolve():
    assert len(ALL_PUSH_CATEGORIES) == 11
    assert all(DEFAULT_ENABLED_CATEGORIES.values())
    resolved = resolve_enabled_categories({"crypto_alerts": False, "unknown_key": False})
    assert resolved[PushCategory.CRYPTO_ALERTS] is False
    assert resolved[PushCategory.INBOX_ITEMS] is True
    assert len(resolved) == 11
