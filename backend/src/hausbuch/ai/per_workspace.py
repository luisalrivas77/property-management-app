"""The model client of one workspace (docs/phases/phase-6.md D260; phase-10.md §7.59 1, D666).

A workspace uses one AI provider at a time (D666). `workspace_provider` names it and the
factory table `WorkspaceModelClients._providers` builds the client for it, so a second provider
(Gemini on Vertex AI, §7.59 2, D667) is one more entry there and one more ModelClient, nothing
in the jobs. Until that provider is built every workspace uses Claude (ANTHROPIC) and there is
no setting for it.

Claude: the Anthropic API key may be typed under Einstellungen › Zugangsschlüssel; a typed key
wins over HAUSBUCH_ANTHROPIC_API_KEY. A job resolves the key of its workspace when it runs
(never from its payload) and gets a client built for that key. Clients are cached by their
provider and the SHA-256 of their key, so a key is never a dict key or compared in clear and one
client serves every job with the same key. A typed key that no longer decrypts gives no client,
never the container's: the job then ends at gate 1 (ai.disabled), like a server without a key.
"""

import hashlib
import threading
from collections.abc import Callable

from sqlalchemy import Connection

from hausbuch.schemas.app_secrets import AppSecretName
from hausbuch.services import app_secrets
from hausbuch.settings import Settings

from .client import ANTHROPIC, AnthropicModelClient, ModelClient

MAX_CLIENTS = 8  # a replaced key leaves its client behind; the cache starts over past this

# Builds a provider's client for one workspace; None when that provider cannot be used (no
# key, or the typed key cannot be read).
ProviderFactory = Callable[[Connection, Settings], ModelClient | None]


def workspace_provider(conn: Connection) -> str:
    """The provider `conn`'s workspace uses (D666). Claude for every workspace until the
    setting Einstellungen › KI › „Anbieter“ arrives with the second provider (§7.59 1–2)."""
    return ANTHROPIC


class WorkspaceModelClients:
    def __init__(
        self, settings: Settings, factory: Callable[[str], ModelClient] | None = None
    ) -> None:
        """`factory` builds Claude's client from a key (tests hand a fake one in)."""
        timeout_s = settings.ai_timeout_s
        self._anthropic_factory = factory or (
            lambda key: AnthropicModelClient(key, timeout_s=timeout_s)
        )
        self._providers: dict[str, ProviderFactory] = {ANTHROPIC: self._anthropic}
        self._lock = threading.Lock()
        self._cache: dict[tuple[str, str], ModelClient] = {}

    def __repr__(self) -> str:
        return "WorkspaceModelClients()"

    def client(self, conn: Connection, settings: Settings) -> ModelClient | None:
        """The client of `conn`'s workspace's provider, or None when the AI layer is off or
        the provider cannot be used (for Claude: no key is set, or the typed key cannot be
        read)."""
        if not settings.ai_enabled:
            return None
        build = self._providers.get(workspace_provider(conn))
        return None if build is None else build(conn, settings)

    def _anthropic(self, conn: Connection, settings: Settings) -> ModelClient | None:
        resolved = app_secrets.workspace_settings(
            conn, settings, [AppSecretName.ANTHROPIC_API_KEY], unreadable="unset"
        )
        key = resolved.anthropic_api_key
        if not key:
            return None
        digest = hashlib.sha256(key.encode()).hexdigest()
        return self._cached((ANTHROPIC, digest), lambda: self._anthropic_factory(key))

    def _cached(self, cache_key: tuple[str, str], make: Callable[[], ModelClient]) -> ModelClient:
        """One client per provider and identity (a key's digest), built once."""
        with self._lock:
            found = self._cache.get(cache_key)
            if found is None:
                if len(self._cache) >= MAX_CLIENTS:
                    self._cache.clear()
                found = self._cache[cache_key] = make()
        return found
