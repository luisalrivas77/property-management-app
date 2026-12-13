"""The rule behind „KI ist aus“ (phase 10 §7.59 4, D668): rules/ai_health.py."""

from datetime import UTC, datetime, timedelta

import pytest

from hausbuch.rules.ai_health import (
    ON,
    AiFailureReason,
    AiHealthState,
    AiOff,
    ai_off,
    failure_reason,
)

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def _failing(n: int, reason: AiFailureReason, *, span: timedelta = timedelta(0)) -> AiHealthState:
    return AiHealthState(
        failures_in_row=n, failure_reason=reason, failing_since=NOW - span, last_failure_at=NOW
    )


@pytest.mark.parametrize(
    ("limit", "status", "retryable", "expected"),
    [
        (True, 400, False, AiFailureReason.LIMIT),
        (True, 429, True, AiFailureReason.LIMIT),  # the limit wins over a retryable 429
        (False, 401, False, AiFailureReason.AUTH),
        (False, 403, False, AiFailureReason.AUTH),
        # Gemini's billing account not eligible yet (phase 10 §7.59 2): not reachable, not auth
        (False, 403, True, AiFailureReason.UNREACHABLE),
        (False, 429, True, AiFailureReason.UNREACHABLE),
        (False, 529, True, AiFailureReason.UNREACHABLE),
        (False, None, True, AiFailureReason.UNREACHABLE),  # timeout, no connection
        (False, 400, False, AiFailureReason.ERROR),
        (False, 404, False, AiFailureReason.ERROR),
        (False, None, False, AiFailureReason.ERROR),
    ],
)
def test_failure_reason(limit, status, retryable, expected):
    assert failure_reason(limit=limit, status=status, retryable=retryable) is expected


def test_no_row_and_no_streak_are_on():
    assert ai_off(None) == ON
    assert ai_off(AiHealthState()) == ON
    # a success (or a reset) cleared the streak; the old reason is gone with it
    assert ai_off(AiHealthState(failures_in_row=0, last_failure_at=NOW)) == ON


def test_three_terminal_failures_in_a_row_are_off():
    assert ai_off(_failing(2, AiFailureReason.ERROR)) == ON
    assert ai_off(_failing(3, AiFailureReason.ERROR)) == AiOff(
        off=True, reason=AiFailureReason.ERROR, since=NOW
    )


def test_retryable_failures_never_count_toward_three():
    """Only terminal failures are counted (the spec's „three terminal failures in a row“): any
    number of unreachable answers within 30 minutes leaves the bar off."""
    assert ai_off(_failing(0, AiFailureReason.UNREACHABLE, span=timedelta(minutes=29))) == ON
    assert ai_off(_failing(2, AiFailureReason.UNREACHABLE, span=timedelta(minutes=5))) == ON


def test_three_terminal_failures_stay_off_when_a_retryable_one_follows():
    """A retryable failure neither counts nor resets the count; the bar names the latest
    reason."""
    state = _failing(3, AiFailureReason.UNREACHABLE, span=timedelta(minutes=2))
    assert ai_off(state) == AiOff(
        off=True, reason=AiFailureReason.UNREACHABLE, since=NOW - timedelta(minutes=2)
    )


@pytest.mark.parametrize("reason", [AiFailureReason.LIMIT, AiFailureReason.AUTH])
def test_one_limit_or_access_answer_is_off(reason):
    assert ai_off(_failing(1, reason)) == AiOff(off=True, reason=reason, since=NOW)
    # a limit answer may be a retryable 429: it lights the bar all the same
    assert ai_off(_failing(0, reason)) == AiOff(off=True, reason=reason, since=NOW)


@pytest.mark.parametrize(
    ("n", "reason"), [(0, AiFailureReason.UNREACHABLE), (1, AiFailureReason.ERROR)]
)
def test_one_passing_failure_is_on(n, reason):
    assert ai_off(_failing(n, reason)) == ON


def test_a_streak_of_30_minutes_is_off():
    since = NOW - timedelta(minutes=30)
    assert ai_off(_failing(0, AiFailureReason.UNREACHABLE, span=timedelta(minutes=29))) == ON
    assert ai_off(_failing(0, AiFailureReason.UNREACHABLE, span=timedelta(minutes=30))) == AiOff(
        off=True, reason=AiFailureReason.UNREACHABLE, since=since
    )


def test_one_failure_after_a_quiet_day_is_on():
    """The 30 minutes span the failing calls, never the time since an old success: a single
    passing failure after two quiet days is not an outage."""
    assert ai_off(_failing(0, AiFailureReason.UNREACHABLE)) == ON


def test_a_missing_reason_reads_as_error():
    state = AiHealthState(failures_in_row=3, failing_since=NOW, last_failure_at=NOW)
    assert ai_off(state).reason is AiFailureReason.ERROR
