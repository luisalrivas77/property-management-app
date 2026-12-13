"""Whether the AI is off for a workspace, from its stored call outcomes (phase 10 §7.59 4, D668).

The AI layer stores one `ai_health` row per workspace, moved by every model call's outcome
(services.ai_health.record_outcome): a success clears the failure streak, a failure counts it
and keeps the reason read from the error. This module is the two pure decisions around it:

- `failure_reason`: the reason of one failed call, best effort from what the client mapped
  (ai.client.ModelCallError keeps only the status, a retryable flag and the spend-limit flag):
  the provider's spend limit → `limit`; 401 or 403 → `auth`; a retryable failure (429, 5xx,
  529, timeout, no connection, Gemini's 403 for a billing account not eligible yet) →
  `unreachable`; anything else → `error`.
- `ai_off`: the bar „KI ist aus“ shows when the AI keeps failing (the spec's three triggers):
  three terminal failures since the last success (`failures_in_row` counts only those: a
  failure the job's retry table would try again, `retryable`, never counts, and never resets
  the count either); or a latest failure that says the limit is reached or the access is
  refused (the same answer will come again); or a failure streak, terminal or not, that has
  lasted 30 minutes (calls were made and none succeeded). A provider that is not reachable
  therefore lights the bar only through the 30 minutes. It clears at the next success, or
  when the workspace's key is saved or deleted (services.ai_health.reset). The 30 minutes are
  measured over the streak itself, from its first failure (`failing_since`) to its latest,
  never from an old success: one passing failure after a quiet day is not an outage.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum


class AiFailureReason(StrEnum):
    LIMIT = "limit"  # „Guthaben oder Grenze erreicht“
    AUTH = "auth"  # „Zugang ungültig“
    UNREACHABLE = "unreachable"  # „Anbieter nicht erreichbar“
    ERROR = "error"  # „Fehler beim Anbieter“


FAILURES_IN_ROW_OFF = 3
STREAK_OFF = timedelta(minutes=30)
# The same answer comes again: one such failure is enough.
LASTING = frozenset({AiFailureReason.LIMIT, AiFailureReason.AUTH})


def failure_reason(*, limit: bool, status: int | None, retryable: bool) -> AiFailureReason:
    """The reason of one failed model call (see the module docstring)."""
    if limit:
        return AiFailureReason.LIMIT
    # A retryable 403 is Gemini's billing account not eligible yet, minutes after the API was
    # enabled (ai.gemini.call_error, 13 Dec 2026): not reachable yet, not refused access.
    if status in (401, 403) and not retryable:
        return AiFailureReason.AUTH
    if retryable:
        return AiFailureReason.UNREACHABLE
    return AiFailureReason.ERROR


@dataclass(frozen=True)
class AiHealthState:
    """The stored row (`ai_health`); the defaults are a workspace that never made a call."""

    failures_in_row: int = 0  # terminal (not retryable) failures since the last success
    failure_reason: AiFailureReason | None = None  # the latest failure's
    failing_since: datetime | None = None  # the first failure of any kind since the success
    last_failure_at: datetime | None = None


@dataclass(frozen=True)
class AiOff:
    off: bool
    reason: AiFailureReason | None = None
    since: datetime | None = None  # the first failure of the streak that turned it off


ON = AiOff(off=False)


def ai_off(state: AiHealthState | None) -> AiOff:
    """Whether the bar shows, why, and since when (see the module docstring)."""
    if state is None or state.failing_since is None:
        return ON  # no failure since the last success (or the last reset)
    reason = state.failure_reason or AiFailureReason.ERROR
    streak = (
        state.last_failure_at - state.failing_since
        if state.last_failure_at is not None
        else timedelta(0)
    )
    if state.failures_in_row >= FAILURES_IN_ROW_OFF or reason in LASTING or streak >= STREAK_OFF:
        return AiOff(off=True, reason=reason, since=state.failing_since)
    return ON
