"""Runtime settings, read from the environment by an explicit load_settings() call.

Nothing is read at import time, so importing hausbuch never depends on the environment.
Names and defaults: docs/phases/phase-1-step-3.md (§3.3, §3.7, §4.7, §6.1, §6.3, §6.4, §8), for
the AI layer docs/phases/phase-2.md §4.5, and for the bank sync, email-in and reminder mail
docs/phases/phase-5.md §4.1, §5.2 and §6.4 (D118, D119, D121, D123): all optional, each feature
off while its values are absent. Phase 6 D163: one FinTS PIN per named credential slot, each the
container secret HAUSBUCH_FINTS_PIN_<SLOT>; HAUSBUCH_FINTS_PIN stays the slot `primary`.

Settings validates itself on construction, so values built directly (tests, the CLI) get the
same checks as values read from the environment.
"""

import os
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import SecretStr

MIN_IBAN_HMAC_KEY_BYTES = 32
MIN_SESSION_KEY_BYTES = 32

BlobStoreKind = Literal["local", "s3"]
BLOB_STORES: tuple[BlobStoreKind, ...] = ("local", "s3")

DEFAULT_MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MiB (step 3 Q13: may be lowered on deploy)
# §4.7: what POST /documents accepts (Q8). Anything else is 415.
DEFAULT_UPLOAD_MEDIA_TYPES = frozenset(
    {
        "application/pdf",
        "image/jpeg",
        "image/png",
        "image/heic",
        "image/webp",
        "text/csv",
        "text/plain",
        "application/xml",
        "text/xml",
        "message/rfc822",
        # A Sparkasse camt export is a ZIP of daily reports (phase 2 D34).
        "application/zip",
        "application/x-zip-compressed",
    }
)
DEFAULT_SESSION_MAX_AGE_S = 12 * 3600  # absolute lifetime (§6.4, Q2)
DEFAULT_SESSION_IDLE_S = 2 * 3600  # idle lifetime, slid forward on use
DEFAULT_WORKER_CONCURRENCY = 2
DEFAULT_SHUTDOWN_GRACE_S = 20  # below uvicorn's --timeout-graceful-shutdown 25 (§3.7, Q15)
# Phase 10 §7.5 (c): a workspace's kept answers are computed again once its data version has
# stayed unchanged this long after a write (api/kept_refresh.py).
DEFAULT_KEPT_REFRESH_QUIET_S = 30

# Phase 2 AI layer (phase-2.md §4.5, D17). Model ids are settings so a tier can change without
# a release; inference_geo is `us` (Luis, 6 Nov 2026: one named processing location).
DEFAULT_AI_MODEL_CLASSIFY = "claude-haiku-5-5"
DEFAULT_AI_MODEL_EXTRACT = "claude-sonnet-5-5"
DEFAULT_AI_MODEL_HARD = "claude-opus-5-5"
InferenceGeo = Literal["us", "global"]
INFERENCE_GEOS: tuple[InferenceGeo, ...] = ("us", "global")
DEFAULT_AI_INFERENCE_GEO: InferenceGeo = "us"
DEFAULT_AI_MAX_PAGES = 100  # pages per request; longer PDFs are split (§5.2)
MAX_AI_PAGES = 600  # the API's limit per request with a 1M context window
DEFAULT_AI_TIMEOUT_S = 120
# Phase 10 §7.59 2 (D667): Gemini on Vertex AI, one model per tier until the eval sets them.
# The EU multi-region endpoint ("eu", aiplatform.eu.rep.googleapis.com) is the one that
# answered for the Gemini 4 models on 13 Dec 2026; the single regions answered 404.
DEFAULT_GEMINI_MODEL_CLASSIFY = "gemini-4-hydrogen"
DEFAULT_GEMINI_MODEL_EXTRACT = "gemini-4-hydrogen"
DEFAULT_GEMINI_MODEL_HARD = "gemini-4-carbon"
DEFAULT_GEMINI_LOCATION = "eu"

# Phase 5 (phase-5.md §4.1, §5.2, §6.4).
DEFAULT_SYNC_APPROVAL_TIMEOUT_S = 300  # D118: wait at most 5 minutes for a pushTAN approval
DEFAULT_INBOX_IMAP_HOST = "imap.gmail.com"  # D121
DEFAULT_INBOX_AUTHSERV_ID = "mx.google.com"  # D121: the only trusted Authentication-Results
DEFAULT_TEM_REGION = "fr-par"  # D123: Scaleway Transactional Email
# Phase 7 chain sources (D181, D192): public endpoints, replaceable by one variable each.
DEFAULT_ESPLORA_URLS = ("https://mempool.space/api", "https://blockstream.info/api")
DEFAULT_ETHERSCAN_URL = "https://api.etherscan.io/v2/api"
DEFAULT_BSC_RPC_URL = "https://bsc-dataseed.bnbchain.org"
DEFAULT_HYPEREVM_RPC_URL = "https://rpc.hyperliquid.xyz/evm"
DEFAULT_SOLANA_RPC_RPS = 4  # the public endpoint's pace; 40 on Helius's Developer plan (Q-O87)
SOLANA_PUBLIC_RPC_URL = "https://api.mainnet-beta.solana.com"  # the default (D181 (d))

# The document_file.media_type CHECK.
_MEDIA_TYPE = re.compile(r"[a-z]+/[a-z0-9.+-]+")
_LABEL = r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?"
_HOST = re.compile(rf"{_LABEL}(\.{_LABEL})*")
_REGION = re.compile(r"[a-z]{2}-[a-z]{3}")  # a Scaleway region (fr-par), part of the TEM URL
# Phase 10 §7.59 2 (D667): parts of the Vertex AI URL, so each is checked before it is used.
_GEMINI_LOCATION = re.compile(r"eu|europe-[a-z]+[0-9]+")
_GEMINI_MODEL = re.compile(r"[a-z0-9][a-z0-9.\-]{0,62}")
_GEMINI_PROJECT = re.compile(r"[a-z][a-z0-9\-]{4,28}[a-z0-9]")
# Phase 6 D163: a credential slot (schemas.bank_sync.CredentialSlot, migration 0025's CHECK) and
# the variable suffix it is read from (the slot upper-cased).
FINTS_PIN_VARIABLE = "HAUSBUCH_FINTS_PIN"
PRIMARY_FINTS_SLOT = "primary"
_FINTS_SLOT = re.compile(r"[a-z][a-z0-9_]{0,31}")
_FINTS_SLOT_SUFFIX = re.compile(r"[A-Z][A-Z0-9_]{0,31}")


class SettingsError(ValueError):
    """A required setting is missing or malformed."""


class FintsPins(Mapping[str, str]):
    """The FinTS PINs by credential slot (phase 6 D163): read-only, hashable like the rest of
    Settings, and its repr names the slots only, never a PIN."""

    __slots__ = ("_pins",)

    def __init__(self, pins: Mapping[str, str] | None = None) -> None:
        self._pins = dict(pins or {})

    def __getitem__(self, slot: str) -> str:
        return self._pins[slot]

    def __iter__(self) -> Iterator[str]:
        return iter(self._pins)

    def __len__(self) -> int:
        return len(self._pins)

    def __hash__(self) -> int:
        return hash(frozenset(self._pins.items()))

    def __repr__(self) -> str:
        return f"FintsPins(slots={sorted(self._pins)})"


@dataclass(frozen=True)
class Settings:
    # Secrets (the URL may carry a password): none of them appears in repr().
    database_url: str = field(repr=False)
    iban_hmac_key: bytes = field(repr=False)
    session_key: bytes = field(repr=False)  # HMAC key of the ceremony cookie (§6.3)
    # WebAuthn relying party (§6.1): the web host, and the browser origin the API sits behind.
    rp_id: str
    origin: str
    blob_store: BlobStoreKind
    cookie_secure: bool = True  # false only for http://localhost (drops the __Host- prefix)
    blob_root: Path | None = None  # blob_store = "local" (dev and tests only)
    s3_bucket: str | None = None  # blob_store = "s3"; credentials via the SDK's chain
    s3_endpoint_url: str | None = None
    s3_region: str | None = None
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES
    upload_media_types: frozenset[str] = DEFAULT_UPLOAD_MEDIA_TYPES
    session_max_age_s: int = DEFAULT_SESSION_MAX_AGE_S
    session_idle_s: int = DEFAULT_SESSION_IDLE_S
    run_worker: bool = True  # the in-process job worker (§3.7)
    worker_concurrency: int = DEFAULT_WORKER_CONCURRENCY
    shutdown_grace_s: int = DEFAULT_SHUTDOWN_GRACE_S
    # Phase 10 §7.5 (c): recompute the recorded kept answers after a change (api/kept_refresh.py).
    kept_refresh: bool = True
    kept_refresh_quiet_s: int = DEFAULT_KEPT_REFRESH_QUIET_S
    # Phase 10 §7.4: warm the kept answers once right after a start (api/kept_start_warm.py).
    kept_warm_at_start: bool = True
    # AI layer (phase 2). Off by default: production turns it on; the key is this variable or
    # typed in the app (D260, services.app_secrets), resolved per job.
    ai_enabled: bool = False
    anthropic_api_key: str | None = field(default=None, repr=False)
    ai_model_classify: str = DEFAULT_AI_MODEL_CLASSIFY
    ai_model_extract: str = DEFAULT_AI_MODEL_EXTRACT
    ai_model_hard: str = DEFAULT_AI_MODEL_HARD
    ai_inference_geo: InferenceGeo = DEFAULT_AI_INFERENCE_GEO
    ai_max_pages: int = DEFAULT_AI_MAX_PAGES
    ai_timeout_s: int = DEFAULT_AI_TIMEOUT_S
    # Phase 10 §7.59 2 (D667): Gemini on Vertex AI for a workspace whose provider is
    # gemini_vertex. No key: the VM's service account (Application Default Credentials); the
    # project defaults to the credentials' own when unset. EU processing only ("eu" or an
    # europe-* region).
    gemini_project: str | None = None
    gemini_location: str = DEFAULT_GEMINI_LOCATION
    gemini_model_classify: str = DEFAULT_GEMINI_MODEL_CLASSIFY
    gemini_model_extract: str = DEFAULT_GEMINI_MODEL_EXTRACT
    gemini_model_hard: str = DEFAULT_GEMINI_MODEL_HARD
    eval_dir: Path | None = None  # Luis's real eval documents, outside the repo (D29)
    # Phase 5 FinTS sync (D118, D119): container secrets, never a column, payload or log line.
    # fints_pin is the slot `primary` (HAUSBUCH_FINTS_PIN); fints_pins holds every slot's PIN by
    # slot name, `primary` included whenever fints_pin is set (phase 6 D163). Both are filled
    # from each other on construction, so either may be given.
    fints_pin: str | None = field(default=None, repr=False)
    fints_pins: Mapping[str, str] = field(default_factory=FintsPins, repr=False)
    fints_product_id: str | None = field(default=None, repr=False)  # the DK registration
    sync_approval_timeout_s: int = DEFAULT_SYNC_APPROVAL_TIMEOUT_S
    # Phase 5 email-in (D121): the Gmail account, its app password and the token address are
    # personal or secret; the label and the hosts are not.
    inbox_imap_user: str | None = field(default=None, repr=False)
    inbox_imap_password: str | None = field(default=None, repr=False)
    inbox_address: str | None = field(default=None, repr=False)  # <user>+<token>@gmail.com
    inbox_label: str | None = None
    inbox_imap_host: str = DEFAULT_INBOX_IMAP_HOST
    inbox_authserv_id: str = DEFAULT_INBOX_AUTHSERV_ID
    # Phase 5 reminder mail (D123): Scaleway Transactional Email.
    tem_secret_key: str | None = field(default=None, repr=False)
    tem_project_id: str | None = None
    tem_region: str = DEFAULT_TEM_REGION
    mail_from: str | None = None  # the sending address on the verified domain
    # ERiC (not built): the Hersteller-ID ELSTER assigned Hausbuch as a software maker; or
    # typed in the app (phase 6 D260 amended (10)). Nothing reads it yet.
    elster_hersteller_id: str | None = field(default=None, repr=False)
    # Phase 6 prices (D167 (3)): the CoinGecko Demo key, sent only in its request header;
    # without it the coin prices come from Kraken alone.
    coingecko_key: SecretStr | None = field(default=None, repr=False)
    # Phase 7 chain sources (D181, D192). Secrets: the Etherscan V2 key (Ethereum, Arbitrum),
    # the Solana RPC URL (a provider's URL carries its key; unset = the public endpoint, D181
    # (d): Solana works without any secret), BNB Smart Chain's JSON-RPC URL (balances only;
    # unset = BNB Chain's public node, a provider's URL carries its key in the path like
    # Solana's) and the optional Helius key (labels only). Plain: the Esplora base URLs tried
    # in order (mempool.space, then Blockstream), the Etherscan-shaped API's URL and the Solana
    # request pace.
    etherscan_key: SecretStr | None = field(default=None, repr=False)
    solana_rpc_url: SecretStr = field(
        default_factory=lambda: SecretStr(SOLANA_PUBLIC_RPC_URL), repr=False
    )
    helius_key: SecretStr | None = field(default=None, repr=False)
    esplora_urls: tuple[str, ...] = DEFAULT_ESPLORA_URLS
    etherscan_url: str = DEFAULT_ETHERSCAN_URL
    bsc_rpc_url: SecretStr = field(
        default_factory=lambda: SecretStr(DEFAULT_BSC_RPC_URL), repr=False
    )
    # HyperEVM's JSON-RPC URL (balances only, phase 7 D180/D181 amended (e)); unset = its
    # public node. Read from the environment only, not typed in the app.
    hyperevm_rpc_url: SecretStr = field(
        default_factory=lambda: SecretStr(DEFAULT_HYPEREVM_RPC_URL), repr=False
    )
    solana_rpc_rps: int = DEFAULT_SOLANA_RPC_RPS
    # Native Web Push (RFC 8291 / RFC 8292): all optional; off while public/private keys unset.
    vapid_public_key: str | None = None
    vapid_private_key: SecretStr | None = field(default=None, repr=False)
    vapid_subject: str | None = None

    def __post_init__(self) -> None:
        if not self.database_url:
            raise SettingsError("HAUSBUCH_DATABASE_URL is not set")
        _check_key("HAUSBUCH_IBAN_HMAC_KEY", self.iban_hmac_key, MIN_IBAN_HMAC_KEY_BYTES)
        _check_key("HAUSBUCH_SESSION_KEY", self.session_key, MIN_SESSION_KEY_BYTES)
        if self.session_key == self.iban_hmac_key:
            raise SettingsError("HAUSBUCH_SESSION_KEY must differ from HAUSBUCH_IBAN_HMAC_KEY")
        self._check_relying_party()
        self._check_blob_store()
        if not self.upload_media_types or not all(
            isinstance(t, str) and _MEDIA_TYPE.fullmatch(t) for t in self.upload_media_types
        ):
            raise SettingsError(
                "HAUSBUCH_UPLOAD_MEDIA_TYPES must be a non-empty list of lower-case media "
                "types such as application/pdf"
            )
        for name, value in (
            ("HAUSBUCH_MAX_UPLOAD_BYTES", self.max_upload_bytes),
            ("HAUSBUCH_SESSION_MAX_AGE_S", self.session_max_age_s),
            ("HAUSBUCH_SESSION_IDLE_S", self.session_idle_s),
            ("HAUSBUCH_WORKER_CONCURRENCY", self.worker_concurrency),
            ("HAUSBUCH_SHUTDOWN_GRACE_S", self.shutdown_grace_s),
            ("HAUSBUCH_KEPT_REFRESH_QUIET_S", self.kept_refresh_quiet_s),
            ("HAUSBUCH_AI_MAX_PAGES", self.ai_max_pages),
            ("HAUSBUCH_AI_TIMEOUT_S", self.ai_timeout_s),
            ("HAUSBUCH_SYNC_APPROVAL_TIMEOUT_S", self.sync_approval_timeout_s),
            ("HAUSBUCH_SOLANA_RPC_RPS", self.solana_rpc_rps),
        ):
            if not isinstance(value, int) or isinstance(value, bool) or value < 1:
                raise SettingsError(f"{name} must be a positive integer")
        if self.session_idle_s > self.session_max_age_s:
            raise SettingsError(
                "HAUSBUCH_SESSION_IDLE_S must not exceed HAUSBUCH_SESSION_MAX_AGE_S"
            )
        self._check_ai()
        self._check_automation()
        self._check_chain_sources()
        self._check_vapid()

    def _check_vapid(self) -> None:
        """Validate optional VAPID ES256 keys (RFC 8292): both set or neither, never logged."""
        has_public = self.vapid_public_key is not None
        has_private = self.vapid_private_key is not None
        if has_public != has_private:
            raise SettingsError(
                "HAUSBUCH_VAPID_PUBLIC_KEY and HAUSBUCH_VAPID_PRIVATE_KEY must both be set"
            )
        if not has_public or not has_private:
            return
        from hausbuch.rules.web_push import (
            decode_p256_private_key,
            decode_p256_public_key_bytes,
            export_p256_public_key_bytes,
        )

        assert self.vapid_public_key is not None and self.vapid_private_key is not None
        try:
            public_raw = decode_p256_public_key_bytes(self.vapid_public_key)
        except ValueError:
            raise SettingsError(
                "HAUSBUCH_VAPID_PUBLIC_KEY must be an unpadded base64url 65-byte P-256 public key"
            ) from None
        try:
            private_key = decode_p256_private_key(self.vapid_private_key.get_secret_value())
        except ValueError:
            raise SettingsError(
                "HAUSBUCH_VAPID_PRIVATE_KEY must be an unpadded base64url 32-byte P-256 private key"
            ) from None
        if export_p256_public_key_bytes(private_key.public_key()) != public_raw:
            raise SettingsError(
                "HAUSBUCH_VAPID_PUBLIC_KEY does not match HAUSBUCH_VAPID_PRIVATE_KEY"
            )
        if self.vapid_subject is None:
            object.__setattr__(self, "vapid_subject", f"https://{self.rp_id}")
        else:
            subject = self.vapid_subject.strip()
            if not (subject.startswith("https://") or subject.startswith("mailto:")):
                raise SettingsError("HAUSBUCH_VAPID_SUBJECT must start with https:// or mailto:")
            object.__setattr__(self, "vapid_subject", subject)

    def _check_chain_sources(self) -> None:
        """Phase 7 (D181): every chain source URL is an http(s) URL with a host. The messages
        name the variables, never their values (the Solana URL may carry a key)."""
        if not self.esplora_urls:
            raise SettingsError("HAUSBUCH_ESPLORA_URL must name at least one URL")
        urls = [("HAUSBUCH_ESPLORA_URL", url) for url in self.esplora_urls]
        urls += [
            ("HAUSBUCH_ETHERSCAN_URL", self.etherscan_url),
            ("HAUSBUCH_BSC_RPC_URL", self.bsc_rpc_url.get_secret_value()),
            ("HAUSBUCH_HYPEREVM_RPC_URL", self.hyperevm_rpc_url.get_secret_value()),
        ]
        urls.append(("HAUSBUCH_SOLANA_RPC_URL", self.solana_rpc_url.get_secret_value()))
        for name, url in urls:
            if not _is_http_url(url):
                raise SettingsError(f"{name} must be an http(s) URL with a host")

    def _merge_fints_pins(self) -> None:
        """Phase 6 D163: fints_pin and fints_pins['primary'] are one value; every slot name
        must be a valid slot and every PIN non-empty. Messages name variables, never values."""
        pins = dict(self.fints_pins)
        for slot, pin in pins.items():
            if not isinstance(slot, str) or not _FINTS_SLOT.fullmatch(slot):
                raise SettingsError(
                    "a FinTS credential slot must match [a-z][a-z0-9_]{0,31} (phase 6 D163)"
                )
            if not isinstance(pin, str) or not pin:
                raise SettingsError(f"{fints_pin_variable(slot)} must not be empty")
        primary = pins.get(PRIMARY_FINTS_SLOT)
        if self.fints_pin is not None:
            if primary is not None and primary != self.fints_pin:
                raise SettingsError(
                    "HAUSBUCH_FINTS_PIN is given twice with different values (fints_pin and "
                    "the slot primary)"
                )
            pins[PRIMARY_FINTS_SLOT] = self.fints_pin
        elif primary is not None:
            object.__setattr__(self, "fints_pin", primary)
        object.__setattr__(self, "fints_pins", FintsPins(pins))

    def _check_automation(self) -> None:
        """Phase 5 (§9): each secret comes with its partner, or neither is set. The messages
        name the variables, never their values."""
        self._merge_fints_pins()
        # Phase 6 D196: a PIN may be typed in the app instead (bank_credential), so the product
        # id alone is valid. Phase 6 D260: the product id may be typed in the app too
        # (app_secret), so a container PIN alone is valid as well; a sync whose workspace has
        # no usable product id from either source fails with bank.not_configured.
        # Phase 6 D260: the inbox's user, password, address and label and the Transactional
        # Email key, project and sender may each be typed in the app (app_secret), so none of
        # them needs its partners in the container; the poll and the digest check the
        # workspace's resolved set when they run (not_configured while one is missing).
        for name, host in (
            ("HAUSBUCH_INBOX_IMAP_HOST", self.inbox_imap_host),
            ("HAUSBUCH_INBOX_AUTHSERV_ID", self.inbox_authserv_id),
        ):
            if not _HOST.fullmatch(host):
                raise SettingsError(f"{name} must be a lower-case host name")
        if not _REGION.fullmatch(self.tem_region):
            raise SettingsError("HAUSBUCH_TEM_REGION must be a Scaleway region such as fr-par")

    def _check_ai(self) -> None:
        # Phase 6 D260: HAUSBUCH_AI_ENABLED=true no longer needs HAUSBUCH_ANTHROPIC_API_KEY;
        # the key may be typed in the app per workspace, and a job whose workspace has neither
        # ends at gate 1 (ai.disabled), as with the AI layer off.
        if self.ai_inference_geo not in INFERENCE_GEOS:
            raise SettingsError(
                f"HAUSBUCH_AI_INFERENCE_GEO must be one of {', '.join(INFERENCE_GEOS)}"
            )
        if self.ai_max_pages > MAX_AI_PAGES:
            raise SettingsError(f"HAUSBUCH_AI_MAX_PAGES must not exceed {MAX_AI_PAGES}")
        for name, model in (
            ("HAUSBUCH_AI_MODEL_CLASSIFY", self.ai_model_classify),
            ("HAUSBUCH_AI_MODEL_EXTRACT", self.ai_model_extract),
            ("HAUSBUCH_AI_MODEL_HARD", self.ai_model_hard),
        ):
            if not model or model != model.strip():
                raise SettingsError(f"{name} must be a model id")
        if not _GEMINI_LOCATION.fullmatch(self.gemini_location):
            raise SettingsError(
                "HAUSBUCH_GEMINI_LOCATION must be eu or a europe-* region (EU processing, D667)"
            )
        for name, model in (
            ("HAUSBUCH_GEMINI_MODEL_CLASSIFY", self.gemini_model_classify),
            ("HAUSBUCH_GEMINI_MODEL_EXTRACT", self.gemini_model_extract),
            ("HAUSBUCH_GEMINI_MODEL_HARD", self.gemini_model_hard),
        ):
            if not _GEMINI_MODEL.fullmatch(model):
                raise SettingsError(f"{name} must be a Gemini model id")
        if self.gemini_project is not None and not _GEMINI_PROJECT.fullmatch(self.gemini_project):
            raise SettingsError("HAUSBUCH_GEMINI_PROJECT must be a Google Cloud project id")

    def _check_relying_party(self) -> None:
        # WebAuthn needs a domain: an IP address is not a valid RP id.
        if not _HOST.fullmatch(self.rp_id) or re.fullmatch(r"[0-9.]+", self.rp_id):
            raise SettingsError(
                "HAUSBUCH_RP_ID must be a lower-case host name without scheme or port, "
                "e.g. hausbuch.example or localhost"
            )
        parts = urlsplit(self.origin)
        try:
            parts.port  # noqa: B018 - raises ValueError on a malformed port
        except ValueError:
            raise SettingsError("HAUSBUCH_ORIGIN has a malformed port") from None
        host = parts.hostname or ""
        if (
            parts.scheme not in ("https", "http")
            or not _HOST.fullmatch(host)
            or parts.netloc.lower() != parts.netloc
            or "@" in parts.netloc
            or parts.path
            or parts.query
            or parts.fragment
        ):
            raise SettingsError(
                "HAUSBUCH_ORIGIN must be scheme://host[:port] in lower case, with no path or "
                "trailing slash, e.g. https://hausbuch.example"
            )
        if parts.scheme == "http" and host != "localhost":
            raise SettingsError("HAUSBUCH_ORIGIN may use plain http only for localhost")
        if host != self.rp_id and not host.endswith("." + self.rp_id):
            raise SettingsError(
                "HAUSBUCH_RP_ID must be the host of HAUSBUCH_ORIGIN or a parent domain of it"
            )
        if not self.cookie_secure and parts.scheme == "https":
            raise SettingsError(
                "HAUSBUCH_COOKIE_SECURE=false is only for an http://localhost origin"
            )

    def _check_blob_store(self) -> None:
        if self.blob_store not in BLOB_STORES:
            raise SettingsError(f"HAUSBUCH_BLOB_STORE must be one of {', '.join(BLOB_STORES)}")
        if self.blob_store == "local" and self.blob_root is None:
            raise SettingsError("HAUSBUCH_BLOB_STORE=local needs HAUSBUCH_BLOB_ROOT")
        if self.blob_store == "s3" and not self.s3_bucket:
            raise SettingsError("HAUSBUCH_BLOB_STORE=s3 needs HAUSBUCH_S3_BUCKET")
        if self.s3_endpoint_url is not None:
            endpoint = urlsplit(self.s3_endpoint_url)
            if endpoint.scheme not in ("https", "http") or not endpoint.hostname:
                raise SettingsError("HAUSBUCH_S3_ENDPOINT_URL must be an http(s) URL")


def load_settings(environ: Mapping[str, str] = os.environ) -> Settings:
    """The API's settings. Required: HAUSBUCH_DATABASE_URL (the app role), the two keys, the
    relying party (HAUSBUCH_RP_ID, HAUSBUCH_ORIGIN) and HAUSBUCH_BLOB_STORE, which has no
    default because a container has no persistent disk: production must say s3 explicitly."""
    blob_store = _required(environ, "HAUSBUCH_BLOB_STORE")
    blob_root = _optional(environ, "HAUSBUCH_BLOB_ROOT")
    media_types = _optional(environ, "HAUSBUCH_UPLOAD_MEDIA_TYPES")
    eval_dir = _optional(environ, "HAUSBUCH_EVAL_DIR")
    return Settings(
        database_url=_required(environ, "HAUSBUCH_DATABASE_URL"),
        iban_hmac_key=_hex_key(environ, "HAUSBUCH_IBAN_HMAC_KEY"),
        session_key=_hex_key(environ, "HAUSBUCH_SESSION_KEY"),
        rp_id=_required(environ, "HAUSBUCH_RP_ID"),
        origin=_required(environ, "HAUSBUCH_ORIGIN"),
        blob_store=blob_store,  # type: ignore[arg-type]  # checked by Settings
        cookie_secure=_bool(environ, "HAUSBUCH_COOKIE_SECURE", True),
        blob_root=None if blob_root is None else Path(blob_root),
        s3_bucket=_optional(environ, "HAUSBUCH_S3_BUCKET"),
        s3_endpoint_url=_optional(environ, "HAUSBUCH_S3_ENDPOINT_URL"),
        s3_region=_optional(environ, "HAUSBUCH_S3_REGION"),
        max_upload_bytes=_int(environ, "HAUSBUCH_MAX_UPLOAD_BYTES", DEFAULT_MAX_UPLOAD_BYTES),
        upload_media_types=(
            DEFAULT_UPLOAD_MEDIA_TYPES
            if media_types is None
            else frozenset(t.strip() for t in media_types.split(",") if t.strip())
        ),
        session_max_age_s=_int(environ, "HAUSBUCH_SESSION_MAX_AGE_S", DEFAULT_SESSION_MAX_AGE_S),
        session_idle_s=_int(environ, "HAUSBUCH_SESSION_IDLE_S", DEFAULT_SESSION_IDLE_S),
        run_worker=_bool(environ, "HAUSBUCH_RUN_WORKER", True),
        worker_concurrency=_int(environ, "HAUSBUCH_WORKER_CONCURRENCY", DEFAULT_WORKER_CONCURRENCY),
        shutdown_grace_s=_int(environ, "HAUSBUCH_SHUTDOWN_GRACE_S", DEFAULT_SHUTDOWN_GRACE_S),
        kept_refresh=_bool(environ, "HAUSBUCH_KEPT_REFRESH", True),
        kept_warm_at_start=_bool(environ, "HAUSBUCH_KEPT_WARM_AT_START", True),
        kept_refresh_quiet_s=_int(
            environ, "HAUSBUCH_KEPT_REFRESH_QUIET_S", DEFAULT_KEPT_REFRESH_QUIET_S
        ),
        ai_enabled=_bool(environ, "HAUSBUCH_AI_ENABLED", False),
        anthropic_api_key=_optional(environ, "HAUSBUCH_ANTHROPIC_API_KEY"),
        ai_model_classify=_optional(environ, "HAUSBUCH_AI_MODEL_CLASSIFY")
        or DEFAULT_AI_MODEL_CLASSIFY,
        ai_model_extract=_optional(environ, "HAUSBUCH_AI_MODEL_EXTRACT")
        or DEFAULT_AI_MODEL_EXTRACT,
        ai_model_hard=_optional(environ, "HAUSBUCH_AI_MODEL_HARD") or DEFAULT_AI_MODEL_HARD,
        ai_inference_geo=(
            _optional(environ, "HAUSBUCH_AI_INFERENCE_GEO") or DEFAULT_AI_INFERENCE_GEO
        ),  # type: ignore[arg-type]  # checked by Settings
        ai_max_pages=_int(environ, "HAUSBUCH_AI_MAX_PAGES", DEFAULT_AI_MAX_PAGES),
        ai_timeout_s=_int(environ, "HAUSBUCH_AI_TIMEOUT_S", DEFAULT_AI_TIMEOUT_S),
        gemini_project=_optional(environ, "HAUSBUCH_GEMINI_PROJECT"),
        gemini_location=_optional(environ, "HAUSBUCH_GEMINI_LOCATION") or DEFAULT_GEMINI_LOCATION,
        gemini_model_classify=_optional(environ, "HAUSBUCH_GEMINI_MODEL_CLASSIFY")
        or DEFAULT_GEMINI_MODEL_CLASSIFY,
        gemini_model_extract=_optional(environ, "HAUSBUCH_GEMINI_MODEL_EXTRACT")
        or DEFAULT_GEMINI_MODEL_EXTRACT,
        gemini_model_hard=_optional(environ, "HAUSBUCH_GEMINI_MODEL_HARD")
        or DEFAULT_GEMINI_MODEL_HARD,
        eval_dir=None if eval_dir is None else Path(eval_dir),
        fints_pin=_optional(environ, FINTS_PIN_VARIABLE),
        fints_pins=_fints_slot_pins(environ),
        fints_product_id=_optional(environ, "HAUSBUCH_FINTS_PRODUCT_ID"),
        sync_approval_timeout_s=_int(
            environ, "HAUSBUCH_SYNC_APPROVAL_TIMEOUT_S", DEFAULT_SYNC_APPROVAL_TIMEOUT_S
        ),
        inbox_imap_user=_optional(environ, "HAUSBUCH_INBOX_IMAP_USER"),
        inbox_imap_password=_optional(environ, "HAUSBUCH_INBOX_IMAP_PASSWORD"),
        inbox_address=_optional(environ, "HAUSBUCH_INBOX_ADDRESS"),
        inbox_label=_optional(environ, "HAUSBUCH_INBOX_LABEL"),
        inbox_imap_host=_optional(environ, "HAUSBUCH_INBOX_IMAP_HOST") or DEFAULT_INBOX_IMAP_HOST,
        inbox_authserv_id=(
            _optional(environ, "HAUSBUCH_INBOX_AUTHSERV_ID") or DEFAULT_INBOX_AUTHSERV_ID
        ),
        tem_secret_key=_optional(environ, "HAUSBUCH_TEM_SECRET_KEY"),
        tem_project_id=_optional(environ, "HAUSBUCH_TEM_PROJECT_ID"),
        tem_region=_optional(environ, "HAUSBUCH_TEM_REGION") or DEFAULT_TEM_REGION,
        mail_from=_optional(environ, "HAUSBUCH_MAIL_FROM"),
        elster_hersteller_id=_optional(environ, "HAUSBUCH_ELSTER_HERSTELLER_ID"),
        coingecko_key=_secret(environ, "HAUSBUCH_COINGECKO_KEY"),
        etherscan_key=_secret(environ, "HAUSBUCH_ETHERSCAN_KEY"),
        solana_rpc_url=_secret(environ, "HAUSBUCH_SOLANA_RPC_URL")
        or SecretStr(SOLANA_PUBLIC_RPC_URL),
        helius_key=_secret(environ, "HAUSBUCH_HELIUS_KEY"),
        esplora_urls=_url_list(environ, "HAUSBUCH_ESPLORA_URL", DEFAULT_ESPLORA_URLS),
        etherscan_url=_optional(environ, "HAUSBUCH_ETHERSCAN_URL") or DEFAULT_ETHERSCAN_URL,
        bsc_rpc_url=_secret(environ, "HAUSBUCH_BSC_RPC_URL") or SecretStr(DEFAULT_BSC_RPC_URL),
        hyperevm_rpc_url=_secret(environ, "HAUSBUCH_HYPEREVM_RPC_URL")
        or SecretStr(DEFAULT_HYPEREVM_RPC_URL),
        solana_rpc_rps=_int(environ, "HAUSBUCH_SOLANA_RPC_RPS", DEFAULT_SOLANA_RPC_RPS),
        vapid_public_key=_optional(environ, "HAUSBUCH_VAPID_PUBLIC_KEY"),
        vapid_private_key=_secret(environ, "HAUSBUCH_VAPID_PRIVATE_KEY"),
        vapid_subject=_optional(environ, "HAUSBUCH_VAPID_SUBJECT"),
    )


def load_admin_database_url(environ: Mapping[str, str] = os.environ) -> str:
    """The schema-owner URL for the CLI (bootstrap, invite, migrations) only, never part of
    Settings: the API process must not hold it (§6.5, §14)."""
    return _required(environ, "HAUSBUCH_ADMIN_DATABASE_URL")


def fints_pin_variable(slot: str) -> str:
    """The container secret that holds a slot's PIN (phase 6 D163): HAUSBUCH_FINTS_PIN for
    `primary`, else HAUSBUCH_FINTS_PIN_<SLOT upper-cased>. rules.bank_sync.pin_variable is the
    same mapping with the slot check; this one assumes a valid slot."""
    if slot == PRIMARY_FINTS_SLOT:
        return FINTS_PIN_VARIABLE
    return f"{FINTS_PIN_VARIABLE}_{slot.upper()}"


# --- Parsing -----------------------------------------------------------------


def _fints_slot_pins(environ: Mapping[str, str]) -> dict[str, str]:
    """Every HAUSBUCH_FINTS_PIN_<SLOT> that is set, by slot name (phase 6 D163). A suffix that
    is no slot name upper-cased, and HAUSBUCH_FINTS_PIN_PRIMARY (the slot primary reads
    HAUSBUCH_FINTS_PIN), are ignored: a connection whose slot has no PIN fails its sync with
    bank.pin_missing, naming the variable to set. An empty value counts as unset."""
    prefix = f"{FINTS_PIN_VARIABLE}_"
    pins: dict[str, str] = {}
    for name in environ:
        if not name.startswith(prefix):
            continue
        suffix = name[len(prefix) :]
        if not _FINTS_SLOT_SUFFIX.fullmatch(suffix) or suffix == PRIMARY_FINTS_SLOT.upper():
            continue
        value = _optional(environ, name)
        if value is not None:
            pins[suffix.lower()] = value
    return pins


def _optional(environ: Mapping[str, str], name: str) -> str | None:
    value = environ.get(name, "").strip()
    return value or None


def _url_list(environ: Mapping[str, str], name: str, default: tuple[str, ...]) -> tuple[str, ...]:
    """One URL, or several separated by commas (tried in order); unset gives the default."""
    value = _optional(environ, name)
    if value is None:
        return default
    return tuple(url.strip() for url in value.split(",") if url.strip())


def _is_http_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
        parts.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError:
        return False
    return parts.scheme in ("https", "http") and bool(parts.hostname)


def _secret(environ: Mapping[str, str], name: str) -> SecretStr | None:
    value = _optional(environ, name)
    return None if value is None else SecretStr(value)


def _required(environ: Mapping[str, str], name: str) -> str:
    value = _optional(environ, name)
    if value is None:
        raise SettingsError(f"{name} is not set")
    return value


def _hex_key(environ: Mapping[str, str], name: str) -> bytes:
    value = _required(environ, name)  # outside the try: SettingsError is a ValueError too
    try:
        return bytes.fromhex(value)
    except ValueError:
        raise SettingsError(f"{name} must be hex-encoded") from None


def _check_key(name: str, key: bytes, minimum: int) -> None:
    if len(key) < minimum:
        raise SettingsError(
            f"{name} must be at least {minimum} bytes ({2 * minimum} hex characters), "
            f"got {len(key)}"
        )


def _bool(environ: Mapping[str, str], name: str, default: bool) -> bool:
    value = _optional(environ, name)
    if value is None:
        return default
    if value.lower() not in ("true", "false"):
        raise SettingsError(f"{name} must be true or false")
    return value.lower() == "true"


def _int(environ: Mapping[str, str], name: str, default: int) -> int:
    value = _optional(environ, name)
    if value is None:
        return default
    if not value.isascii() or not value.isdigit():
        raise SettingsError(f"{name} must be a positive integer")
    return int(value)
