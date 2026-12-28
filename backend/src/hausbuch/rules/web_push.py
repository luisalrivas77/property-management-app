"""Pure Web Push rules and cryptography (RFC 8291 aes128gcm + RFC 8292 VAPID ES256).

Uses only Python's standard library and `cryptography` (already locked in the repo).
Nothing here performs I/O, reads the database, or logs secrets/endpoints.
"""

from __future__ import annotations

import base64
import hashlib
import ipaddress
import json
import os
import struct
import time
from collections.abc import Mapping
from datetime import datetime, timedelta
from enum import StrEnum
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hmac import HMAC
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

DEFAULT_TZ = ZoneInfo("Europe/Berlin")
MAX_ENDPOINT_LENGTH = 2048
RECORD_SIZE = 4096
DEFAULT_TTL_S = 12 * 3600
DEFAULT_URGENCY = "high"
VALID_URGENCIES = frozenset({"very-low", "low", "normal", "high"})
P256_PUBLIC_KEY_BYTES = 65
P256_PRIVATE_KEY_BYTES = 32
AUTH_SECRET_BYTES = 16
SALT_BYTES = 16
KEY_INFO_PREFIX = b"WebPush: info\x00"
CEK_INFO = b"Content-Encoding: aes128gcm\x00"
NONCE_INFO = b"Content-Encoding: nonce\x00"
# RFC 8291 §4 / RFC 8188 §2: final record delimiter byte.
FINAL_RECORD_DELIMITER = b"\x02"

_BLOCKED_HOST_SUFFIXES = (".local", ".internal", ".localhost")
_BLOCKED_HOSTS = frozenset({"localhost", "localhost.localdomain"})


class PushCategory(StrEnum):
    BANK_SYNC_AND_STATEMENTS = "bank_sync_and_statements"
    SALARY_AND_RENT = "salary_and_rent"
    INBOX_ITEMS = "inbox_items"
    INVEST_BUDGET_READY = "invest_budget_ready"
    BUDGET_CROSSED = "budget_crossed"
    GOAL_PLAN_MOVED = "goal_plan_moved"
    CRYPTO_ALERTS = "crypto_alerts"
    DEDUCTIBLE_FOUND = "deductible_found"
    DEADLINES = "deadlines"
    FLAT_RATE_SHORTFALL = "flat_rate_shortfall"
    MORTGAGE_RATE_MOVE = "mortgage_rate_move"


ALL_PUSH_CATEGORIES: tuple[PushCategory, ...] = tuple(PushCategory)
DEFAULT_ENABLED_CATEGORIES: dict[PushCategory, bool] = {
    category: True for category in ALL_PUSH_CATEGORIES
}


def resolve_enabled_categories(stored: Mapping[str, bool] | None) -> dict[PushCategory, bool]:
    """Resolve stored category flags, defaulting missing keys to True and ignoring unknown ones."""
    resolved = dict(DEFAULT_ENABLED_CATEGORIES)
    if not stored:
        return resolved
    for category in ALL_PUSH_CATEGORIES:
        raw = stored.get(category.value)
        if isinstance(raw, bool):
            resolved[category] = raw
    return resolved


# --- Base64url helpers ---------------------------------------------------------------------


def b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def b64url_decode(value: str) -> bytes:
    if not isinstance(value, str) or not value:
        raise ValueError("must be a non-empty base64url string")
    # Reject whitespace or non-base64url characters early.
    if any(
        ch not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_" for ch in value
    ):
        raise ValueError("must be unpadded base64url")
    padding = "=" * (-len(value) % 4)
    try:
        return base64.urlsafe_b64decode(value + padding)
    except Exception as exc:  # noqa: BLE001 - normalize decoding errors
        raise ValueError("invalid base64url encoding") from exc


# --- P-256 key parsing & generation --------------------------------------------------------


def decode_p256_public_key_bytes(public_key_b64: str) -> bytes:
    raw = b64url_decode(public_key_b64)
    if len(raw) != P256_PUBLIC_KEY_BYTES or raw[0] != 0x04:
        raise ValueError("P-256 public key must be 65 uncompressed bytes starting with 0x04")
    # Confirm the bytes represent a valid point on SECP256R1.
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw)
    return raw


def decode_p256_private_key(private_key_b64: str) -> ec.EllipticCurvePrivateKey:
    raw = b64url_decode(private_key_b64)
    if len(raw) != P256_PRIVATE_KEY_BYTES:
        raise ValueError("P-256 private key must be 32 bytes")
    scalar = int.from_bytes(raw, "big")
    if scalar == 0:
        raise ValueError("P-256 private key must be non-zero")
    return ec.derive_private_key(scalar, ec.SECP256R1())


def decode_auth_secret(auth_b64: str) -> bytes:
    raw = b64url_decode(auth_b64)
    if len(raw) != AUTH_SECRET_BYTES:
        raise ValueError("Web Push auth secret must be 16 bytes")
    return raw


def export_p256_public_key_bytes(public_key: ec.EllipticCurvePublicKey) -> bytes:
    return public_key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def generate_vapid_keypair() -> tuple[str, str]:
    """Generate a fresh VAPID P-256 keypair encoded as unpadded base64url `(public, private)`."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    public_raw = export_p256_public_key_bytes(private_key.public_key())
    private_raw = private_key.private_numbers().private_value.to_bytes(
        P256_PRIVATE_KEY_BYTES, "big"
    )
    return b64url_encode(public_raw), b64url_encode(private_raw)


# --- Endpoint SSRF validation --------------------------------------------------------------


def is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """True when an IP address must not be contacted by Web Push delivery."""
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return is_blocked_ip(ip.ipv4_mapped)
        # RFC 6052 well-known NAT64 prefix 64:ff9b::/96 embeds an IPv4 address in the low 32 bits.
        if ip in ipaddress.IPv6Network("64:ff9b::/96"):
            return is_blocked_ip(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_push_endpoint(endpoint: str) -> str:
    """Validate a Web Push URL against scheme, length, creds, port, and SSRF targets."""
    if not isinstance(endpoint, str):
        raise ValueError("push endpoint must be a string")
    value = endpoint.strip()
    if not value or len(value) > MAX_ENDPOINT_LENGTH:
        raise ValueError("push endpoint length is invalid")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch.isspace() for ch in value):
        raise ValueError("push endpoint contains invalid characters")
    parts = urlsplit(value)
    try:
        port = parts.port
    except ValueError as exc:
        raise ValueError("push endpoint has a malformed port") from exc
    if parts.scheme != "https":
        raise ValueError("push endpoint must use https")
    if port not in (None, 443):
        raise ValueError("push endpoint must use port 443")
    if parts.username is not None or parts.password is not None or "@" in parts.netloc:
        raise ValueError("push endpoint must not contain credentials")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise ValueError("push endpoint must have a host")
    if host in _BLOCKED_HOSTS or host.endswith(_BLOCKED_HOST_SUFFIXES):
        raise ValueError("push endpoint host is not allowed")
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None and is_blocked_ip(ip):
        raise ValueError("push endpoint IP address is not allowed")
    return value


def endpoint_host(endpoint: str) -> str:
    """Return only the host of a push endpoint for safe display (never the full secret path)."""
    return (urlsplit(endpoint).hostname or "").lower()


def endpoint_hash(endpoint: str) -> str:
    """Return the hex SHA-256 digest of a push endpoint so clients can match their own device."""
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


# --- HKDF (RFC 5869, SHA-256) --------------------------------------------------------------


def _hkdf_extract(salt: bytes, ikm: bytes) -> bytes:
    mac = HMAC(salt, hashes.SHA256())
    mac.update(ikm)
    return mac.finalize()


def _hkdf_expand(prk: bytes, info: bytes, length: int) -> bytes:
    # RFC 8291 only needs lengths <= 32 bytes (single SHA-256 block).
    if length < 1 or length > 32:
        raise ValueError("unsupported HKDF output length")
    mac = HMAC(prk, hashes.SHA256())
    mac.update(info)
    mac.update(b"\x01")
    return mac.finalize()[:length]


# --- RFC 8291 aes128gcm payload encryption -------------------------------------------------


def encrypt_web_push_payload(
    plaintext: bytes,
    p256dh_b64: str,
    auth_b64: str,
    *,
    salt: bytes | None = None,
    local_private_key: ec.EllipticCurvePrivateKey | None = None,
) -> bytes:
    """Encrypt `plaintext` per RFC 8291 using the `aes128gcm` content coding (RFC 8188).

    Optional `salt` and `local_private_key` exist strictly for deterministic RFC test vectors.
    """
    ua_public_bytes = decode_p256_public_key_bytes(p256dh_b64)
    ua_public_key = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), ua_public_bytes)
    auth_secret = decode_auth_secret(auth_b64)

    if salt is None:
        salt = os.urandom(SALT_BYTES)
    elif len(salt) != SALT_BYTES:
        raise ValueError("salt must be 16 bytes")

    if local_private_key is None:
        local_private_key = ec.generate_private_key(ec.SECP256R1())
    as_public_bytes = export_p256_public_key_bytes(local_private_key.public_key())

    ecdh_secret = local_private_key.exchange(ec.ECDH(), ua_public_key)
    prk_key = _hkdf_extract(auth_secret, ecdh_secret)
    key_info = KEY_INFO_PREFIX + ua_public_bytes + as_public_bytes
    ikm = _hkdf_expand(prk_key, key_info, 32)

    prk = _hkdf_extract(salt, ikm)
    cek = _hkdf_expand(prk, CEK_INFO, 16)
    nonce = _hkdf_expand(prk, NONCE_INFO, 12)

    padded = plaintext + FINAL_RECORD_DELIMITER
    if len(padded) > RECORD_SIZE - 16:
        raise ValueError("Web Push payload exceeds single aes128gcm record size")
    ciphertext = AESGCM(cek).encrypt(nonce, padded, None)

    header = salt + struct.pack(">IB", RECORD_SIZE, len(as_public_bytes)) + as_public_bytes
    return header + ciphertext


# --- RFC 8292 VAPID ES256 headers ----------------------------------------------------------


def _audience_for_endpoint(endpoint: str) -> str:
    parts = urlsplit(endpoint)
    host = (parts.hostname or "").lower()
    if ":" in host:
        host = f"[{host}]"
    port = parts.port
    if port is not None and port != 443:
        return f"https://{host}:{port}"
    return f"https://{host}"


def build_vapid_headers(
    endpoint: str,
    subject: str,
    private_key_b64: str,
    public_key_b64: str,
    *,
    now_ts: int | None = None,
    ttl_s: int = DEFAULT_TTL_S,
    urgency: str = DEFAULT_URGENCY,
) -> dict[str, str]:
    """Build RFC 8292 VAPID Authorization + RFC 8030/8291 headers for a Web Push POST."""
    if urgency not in VALID_URGENCIES:
        raise ValueError("invalid Web Push urgency")
    clean_endpoint = validate_push_endpoint(endpoint)
    private_key = decode_p256_private_key(private_key_b64)
    decode_p256_public_key_bytes(public_key_b64)
    ts = int(time.time()) if now_ts is None else now_ts

    header_json = json.dumps({"typ": "JWT", "alg": "ES256"}, separators=(",", ":")).encode("utf-8")
    claims_json = json.dumps(
        {
            "aud": _audience_for_endpoint(clean_endpoint),
            "exp": ts + ttl_s,
            "sub": subject,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    signing_input = f"{b64url_encode(header_json)}.{b64url_encode(claims_json)}".encode("ascii")
    der_sig = private_key.sign(signing_input, ec.ECDSA(hashes.SHA256()))
    r, s = decode_dss_signature(der_sig)
    raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
    jwt = f"{signing_input.decode('ascii')}.{b64url_encode(raw_sig)}"

    return {
        "Authorization": f"vapid t={jwt}, k={public_key_b64}",
        "Content-Encoding": "aes128gcm",
        "TTL": str(ttl_s),
        "Urgency": urgency,
        "Content-Type": "application/octet-stream",
    }


# --- Quiet hours scheduling ----------------------------------------------------------------


def _in_quiet_window(hour: int, start_hour: int, end_hour: int) -> bool:
    if start_hour == end_hour:
        return False
    if start_hour < end_hour:
        return start_hour <= hour < end_hour
    return hour >= start_hour or hour < end_hour


def compute_deliver_after(
    now: datetime,
    *,
    quiet_hours_enabled: bool,
    quiet_start_hour: int = 22,
    quiet_end_hour: int = 7,
    tz: ZoneInfo = DEFAULT_TZ,
) -> datetime:
    """Return UTC delivery time respecting local quiet hours (default 22:00-07:00 Europe/Berlin)."""
    utc_tz = now.tzinfo or ZoneInfo("UTC")
    local = now.astimezone(tz)
    if not quiet_hours_enabled or not _in_quiet_window(
        local.hour, quiet_start_hour, quiet_end_hour
    ):
        return (
            now.astimezone(ZoneInfo("UTC"))
            if now.tzinfo is not None
            else now.replace(tzinfo=utc_tz)
        )

    target_date = local.date()
    if quiet_start_hour > quiet_end_hour and local.hour >= quiet_start_hour:
        target_date = target_date + timedelta(days=1)
    target_local = datetime(
        target_date.year,
        target_date.month,
        target_date.day,
        quiet_end_hour,
        0,
        0,
        tzinfo=tz,
    )
    return target_local.astimezone(ZoneInfo("UTC"))


def next_morning_digest_at(
    now: datetime,
    *,
    hour: int = 8,
    tz: ZoneInfo = DEFAULT_TZ,
) -> datetime:
    """Return the target UTC timestamp for the daily morning digest (`08:00 Europe/Berlin`)."""
    local = now.astimezone(tz)
    target = datetime(local.year, local.month, local.day, hour, 0, 0, tzinfo=tz)
    return target.astimezone(ZoneInfo("UTC"))
