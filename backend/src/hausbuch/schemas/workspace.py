"""Workspace = the row-level-security tenant. Not the same thing as an Owner."""

from datetime import datetime
from uuid import UUID

from pydantic import Field

from .advice import AdviceMode
from .ai import AiProvider
from .common import Record, Schema


class Workspace(Schema):
    """One household. Every other table carries workspace_id and is filtered by RLS."""

    id: UUID
    name: str = Field(min_length=1, max_length=200)
    created_at: datetime
    # Phase 2 settings (migration 0005), changed only with a workspace.settings_changed event.
    ai_tenant_documents: bool = False  # tenant documents may be sent to the model (D16)
    auto_accept_llm: bool = False  # LLM categorizations may auto-confirm (D26)
    reminder_emails: bool = False  # phase 5 (migration 0019, D123): the daily digest is mailed
    # Phase 6 (migration 0025, D168): private-account lines and the depot's documents may be
    # sent to the model, switched on with both owners' consent.
    ai_private_accounts: bool = False
    # Phase 9 (migration 0048, D251): what the plan and its explanation may name.
    advice_mode: AdviceMode = AdviceMode.OWN_USE
    # Phase 10 §7.59 1 (migration 0075, D666): the one provider the workspace's AI calls go to.
    ai_provider: AiProvider = AiProvider.ANTHROPIC
    # Phase 12 D689 (migration 0077): „Echte Abgabe erlauben“, changed only with its own
    # workspace.elster_live_changed event; off by default.
    elster_live: bool = False
    # Phase 12 Q-O433 (a) (migration 0081): Person A of the joint return, the owner who sends;
    # None: not chosen (the owner whose certificate is stored, else the first by name).
    elster_sender_owner_id: UUID | None = None
    # Notfallordner (migration 0084): optional emergency contacts and storage-location notes.
    emergency_contacts: str | None = None
    emergency_notes: str | None = None


class AppUser(Record):
    """A person who can sign in. Auth credentials (passkey / TOTP) land with the API PR."""

    email: str = Field(pattern=r"^[^@\sA-Z]+@[^@\sA-Z]+$")  # stored lower-case
    display_name: str = Field(min_length=1)
