"""The judge job's answer read into a judgement (docs/phases/phase-10.md §7.18 (e) 3, D333).

Pure: no I/O. A refused output stores nothing (the payment then has no judgement): JSON that is
no object of the schema's shape, an unknown kind, interval or confidence, an empty reason or
one over REASON_MAX characters, a `subscription` without its interval. Enum values are
compared case-insensitively (a structured-outputs caveat, as rules for the other jobs). The
confidence word becomes the stored number by code (0.90 / 0.60 / 0.30), never by the model.
"""

import json
from dataclasses import dataclass
from decimal import Decimal

from hausbuch.schemas.judgement import REASON_MAX, SpendingJudgementOutput
from hausbuch.schemas.recurring import RecurringInterval, SpendingJudgementKind

CONFIDENCE: dict[str, Decimal] = {
    "high": Decimal("0.90"),
    "medium": Decimal("0.60"),
    "low": Decimal("0.30"),
}


@dataclass(frozen=True)
class Judgement:
    """A judgement as stored: kind, interval, confidence as a number, reason."""

    kind: SpendingJudgementKind
    interval: RecurringInterval | None
    confidence: Decimal
    reason: str


def read_output(text: str) -> tuple[SpendingJudgementOutput, Judgement]:
    """The model's answer and the judgement to store; raises ValueError when it is refused
    (see the module)."""
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("judgement is not an object")
    for key in ("kind", "interval", "confidence"):
        value = data.get(key)
        if isinstance(value, str):
            value = value.strip().lower()
            data[key] = None if key == "interval" and value in ("", "null", "none") else value
    out = SpendingJudgementOutput.model_validate(data)
    reason = " ".join(out.reason.split())
    if not reason or len(reason) > REASON_MAX:
        raise ValueError("the reason is empty or too long")
    if out.kind is SpendingJudgementKind.SUBSCRIPTION and out.interval is None:
        raise ValueError("a subscription names its interval")
    interval = None if out.kind is SpendingJudgementKind.ONE_OFF_PURCHASE else out.interval
    return out, Judgement(out.kind, interval, CONFIDENCE[out.confidence], reason)
