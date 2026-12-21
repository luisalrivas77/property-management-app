"""Schemas for native Web Push notifications (RFC 8291/8292)."""

from datetime import datetime
from enum import StrEnum
from uuid import UUID

from pydantic import Field

from hausbuch.rules.web_push import PushCategory

from .common import Schema


class PushDeliveryStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"
    SKIPPED = "skipped"


class PushSubscriptionCreate(Schema):
    """Browser PushSubscription serialized for storage."""

    endpoint: str = Field(min_length=1, max_length=2048)
    p256dh: str = Field(min_length=1, max_length=256)
    auth: str = Field(min_length=1, max_length=64)
    device_label: str = Field(default="", max_length=120)


class PushSubscriptionView(Schema):
    """Safe view of a push subscription: never exposes p256dh, auth, or the full endpoint."""

    id: UUID
    device_label: str
    endpoint_host: str
    endpoint_hash: str
    created_at: datetime
    last_used_at: datetime | None = None


class PushPreferencesView(Schema):
    """Per-user Web Push privacy, quiet-hours, and category settings."""

    show_amounts: bool = False
    quiet_hours_enabled: bool = True
    quiet_start_hour: int = Field(default=22, ge=0, le=23)
    quiet_end_hour: int = Field(default=7, ge=0, le=23)
    enabled_categories: dict[PushCategory, bool]


class PushPreferencesPatch(Schema):
    """Partial update to per-user Web Push preferences."""

    show_amounts: bool | None = None
    quiet_hours_enabled: bool | None = None
    quiet_start_hour: int | None = Field(default=None, ge=0, le=23)
    quiet_end_hour: int | None = Field(default=None, ge=0, le=23)
    enabled_categories: dict[PushCategory, bool] | None = None


class PushConfigResponse(Schema):
    """GET /api/push/config response for Settings › Handy-Push."""

    configured: bool
    vapid_public_key: str | None = None
    subscriptions: list[PushSubscriptionView] = Field(default_factory=list)
    preferences: PushPreferencesView


class PushTestResult(Schema):
    """POST /api/push/test response with delivery counts only."""

    sent: int = 0
    failed: int = 0
    revoked: int = 0
