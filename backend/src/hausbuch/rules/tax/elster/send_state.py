"""The state around a send (docs/phases/phase-12.md §10, D689, D694, D695 as amended; fixture
elster_send_state.yaml). Pure: the year's transmission rows and confirmations in, what the year
is and what a send or an answer may do out. The service reads the rows once under the workspace
lock and writes what this module allows.

- **Filed**: a real send whose finished row went through (`ok`), or whose unknown outcome a
  person answered „angekommen“. A test send never counts.
- **Unknown**: a real send's started row nothing follows (the process died, or it still runs:
  the service tells the two apart by the lock), or its finished row of outcome `unknown` no
  answer follows. Never retried; answered once (`answer_target`).
- **The boundary**: every real send's started row closes the confirmations recorded before it
  (§10 (5): „the old ones name a send that is closed“). A confirmation counts only for the hash
  it names and only after the last real send of the year began.
- **The order of the refusals** (each fixture case has one result): a call in flight, an unknown
  outcome, already sent, then the preview: the hash sent is not the current one, or it was
  confirmed only before a closed send (`elster.preview_stale`); then the check's blockers in
  their order (§9, `blockers.check`, the other owner's confirmation among them); last the
  sender's own confirmation of this preview (`elster.preview_stale`). A test send needs no
  confirmation and is never refused as already sent (REAL_ONLY_BLOCKERS).
- **The runner's outcome** (`outcome_of`): the table that turns one answer into the finished
  row's outcome and ERiC code. The table's CHECK stores an `unknown` outcome without a code and
  every other with one, so a send whose arrival cannot be known (no answer, a transfer error
  after the data may have left, ERiC OK without a ticket) is `unknown`; ERiC's refusal before
  sending is `rejected`, the server's refusal too; a failure before anything left (the
  certificate, the PIN, the connection to the server) is `failed`.
"""

from __future__ import annotations

from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from hausbuch.schemas.elster import ElsterIssue

SENDS = ("test_send", "send")
YearStatus = Literal["filed", "outcome_unknown", "not_filed"]

# ERiC's transfer codes after which the data may have reached the server (eric_fehlercodes.h,
# 45.2.6.0): a general communication error, an error in the exchange, an answer that was not
# encrypted, no answer from the clearing office, a timeout, „sonstiger Fehler“.
UNKNOWN_TRANSFER = frozenset({610101200, 610101271, 610101274, 610101279, 610101283, 610101291})
# The server answered with an error in the transfer or the data header: it refused the data.
SERVER_REFUSED = frozenset({610101210, 610101292})
# The other transfer codes (no connection, the proxy, the setup) and the certificate's
# (ERIC_CRYPT_*) stop before anything leaves.
_TRANSFER = range(610101000, 610102000)
_CRYPT = range(610201000, 610202000)


@dataclass(frozen=True)
class Call:
    """One elster_transmission row as the state needs it; `at` orders rows and confirmations
    (the recorded time, or the fixture's position)."""

    id: Hashable
    purpose: str
    phase: Literal["started", "finished", "answered"]
    test_mark: bool
    at: Any
    xml_sha256: str | None = None
    follows_id: Hashable | None = None
    outcome: str | None = None


@dataclass(frozen=True)
class Confirmation:
    role: Literal["sender", "other_owner", "waiver"]
    at: Any
    xml_sha256: str | None = None
    waiver_key: str | None = None


@dataclass(frozen=True)
class SendLog:
    """What the year's log says, for one XML hash."""

    filed: bool
    unknown: tuple[Call, ...]  # the real sends' rows a person's answer would follow
    test_unknown: tuple[Call, ...]  # the same for test sends (never block a real send)
    sender_confirmed: bool
    other_owner_confirmed: bool
    stale: bool  # confirmations of this hash exist, all before a later real send began
    waivers: tuple[str, ...]

    @property
    def status(self) -> YearStatus:
        if self.filed:
            return "filed"
        return "outcome_unknown" if self.unknown else "not_filed"


def _open_unknown(calls: Sequence[Call], purpose: str) -> list[Call]:
    """The rows of `purpose` whose outcome is open: a started row nothing follows, or a finished
    row of outcome unknown nothing follows. Each is what an answer follows."""
    followed = {c.follows_id: c for c in calls if c.follows_id is not None}
    out = []
    for c in calls:
        if c.purpose != purpose or c.phase != "started":
            continue
        follower = followed.get(c.id)
        if follower is None:
            out.append(c)
        elif (
            follower.phase == "finished"
            and follower.outcome == "unknown"
            and follower.id not in followed
        ):
            out.append(follower)
    return sorted(out, key=lambda c: c.at)


def _filed(calls: Iterable[Call]) -> bool:
    return any(
        c.purpose == "send" and c.phase in ("finished", "answered") and c.outcome == "ok"
        for c in calls
    )


def boundary(calls: Iterable[Call]) -> Any | None:
    """When the year's last real send began (None: none did)."""
    starts = [c.at for c in calls if c.purpose == "send" and c.phase == "started"]
    return max(starts) if starts else None


def read_log(
    calls: Sequence[Call], confirmations: Sequence[Confirmation], xml_sha256: str | None
) -> SendLog:
    """The year's state for a send of `xml_sha256` (None: no preview yet)."""
    since = boundary(calls)

    def fresh(c: Confirmation) -> bool:
        return since is None or c.at > since

    mine = [c for c in confirmations if c.role != "waiver" and c.xml_sha256 == xml_sha256]
    return SendLog(
        filed=_filed(calls),
        unknown=tuple(_open_unknown(calls, "send")),
        test_unknown=tuple(_open_unknown(calls, "test_send")),
        sender_confirmed=any(c.role == "sender" and fresh(c) for c in mine),
        other_owner_confirmed=any(c.role == "other_owner" and fresh(c) for c in mine),
        stale=bool(mine) and not any(fresh(c) for c in mine),
        waivers=tuple(
            sorted({c.waiver_key for c in confirmations if c.role == "waiver" and c.waiver_key})
        ),
    )


def refusal(
    log: SendLog,
    *,
    test: bool,
    request_hash: str,
    current_hash: str | None,
    in_flight: bool,
    issues: Sequence[ElsterIssue],
) -> str | None:
    """The first reason a send is refused, in the order of the module docstring; None: it may
    go. `issues` are blocks.check's for this purpose (a test send's skip the real-only ones)."""
    if in_flight:
        return "elster.call_in_flight"
    if log.unknown:
        return "elster.outcome_unknown"
    if not test and log.filed:
        return "elster.already_sent"
    if current_hash is None or request_hash != current_hash:
        return "elster.preview_stale"
    if not test and log.stale:
        return "elster.preview_stale"
    for issue in issues:
        if issue.severity == "blocker":
            return issue.code
    if not test and not log.sender_confirmed:
        return "elster.preview_stale"
    return None


def answer_target(calls: Sequence[Call], *, in_flight: bool) -> tuple[Call | None, str | None]:
    """(the row a person's answer follows, None) or (None, the refusal): a real send's open
    outcome first, then a test send's; refused while a call is in flight (§10 (5))."""
    if in_flight:
        return None, "elster.call_in_flight"
    for purpose in ("send", "test_send"):
        found = _open_unknown(calls, purpose)
        if found:
            return found[-1], None
    return None, "elster.nothing_to_answer"


def outcome_of(purpose: str, answer: dict | None) -> tuple[str, int | None]:
    """(outcome, ERiC's code to store) of one runner answer (the module docstring's table)."""
    if not answer:
        return "unknown", None
    code = answer.get("code")
    if not isinstance(code, int) or isinstance(code, bool):
        return "unknown", None  # ERiC never answered: nothing to store but the open outcome
    sends = purpose in SENDS
    if answer.get("ok") is True:
        if sends and not answer.get("transfer_ticket"):
            return "unknown", None
        return "ok", code
    if sends:
        if code in UNKNOWN_TRANSFER:
            return "unknown", None
        if code in SERVER_REFUSED:
            return "rejected", code
        if answer.get("stage") != "process" or code in _TRANSFER or code in _CRYPT:
            return "failed", code
        return "rejected", code
    return ("rejected" if answer.get("stage") == "process" else "failed"), code
