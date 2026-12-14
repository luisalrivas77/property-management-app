"""The categorisation eval (phase 10 §7.59, D672): how well a provider and model suggest a bank
line's category, the job the app runs most (jobs.matching._categorize).

A case file holds bank lines with the category a person gave them. Two kinds exist:

- the synthetic set in the repository (tests/evals/categorize_cases.py): fictional German
  bank lines, one or more per household group and per rental category, `tier` "synthetic";
- an export of the household's real lines (`hausbuch evals categorize-export`,
  hausbuch.evals.categorize_export), kept outside the repository. Its cases carry `tier`
  "person" (a category a person typed or changed: the main truth) or "confirmed_ai" (a model's
  category a person confirmed as proposed: a weaker tier, scored apart and never mixed into
  the main score), and an `origin`: typed (no model answer before), changed_ai (a model's
  different answer was overruled), kept_ai (a person re-saved the model's category), or
  confirmed_ai (confirmed as proposed).

Each case's `input` is the request's data as the app sends it (services.matching's
categorize_input or household_categorize_input, minimised, without the transaction id) apart
from `similar`, the earlier confirmed answers of the same payee, kept beside it: a real line's
later confirmed lines may carry the very category scored against, so a run is cold (no similar
answers) unless `with_similar` asks for them.

A run asks the app's own requests (categorize_request, categorize_household_request) the way
the job does: the first tier, the hard tier once when the answer is `ambiguous`, one more send
of the same request on a refusal, a max_tokens stop, an unparsable answer or parts that do not
sum to the line; the last answer that parsed is scored. One line per request, as the job sends
it: putting several lines into one prompt would no longer test the job.

Scores per tier and account: exact category; right group (household: the taxonomy's group;
rental: RENTAL_GROUPS); how many answers would be auto-confirmed with the workspace's
auto_accept_llm on (rules.review.route plus the matcher-owned and split guard of
services.matching._llm_guarded) and how many of those are wrong: the dangerous case, since they
skip the review queue.
"""

import json
import threading
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID

from hausbuch.ai.client import ModelCallError, ModelClient, ModelRequest, tier_model
from hausbuch.ai.requests import (
    HOUSEHOLD_MODEL_CODES,
    LLM_CONFIDENCE,
    categorize_household_request,
    categorize_request,
    parse_match,
)
from hausbuch.rules.allocations import check_sum
from hausbuch.rules.errors import RuleError
from hausbuch.rules.household.taxonomy import TAXONOMY, allowed_categories
from hausbuch.rules.review import route
from hausbuch.schemas.allocation import (
    AllocationCategory,
    AllocationDraft,
    AllocationMethod,
    AllocationSet,
    LlmMatchOutput,
    RoutingDecision,
    RoutingInput,
)
from hausbuch.schemas.enums import AccountPurpose, ImportStatus
from hausbuch.settings import Settings

C = AllocationCategory
FORMAT = "hausbuch-categorize-eval/1"
RENTAL, PRIVATE = "rental", "private"
SYNTHETIC, PERSON, CONFIRMED_AI = "synthetic", "person", "confirmed_ai"
TIERS = (SYNTHETIC, PERSON, CONFIRMED_AI)
ORIGINS = ("typed", "changed_ai", "kept_ai", "confirmed_ai")
DEFAULT_LIMIT = 150
ABORT_AFTER = 3  # call failures in a row: the provider refuses, stop spending
RETRY_WAITS = (2.0, 8.0)  # seconds before sending a retryable failure (429, 5xx) again
DEFAULT_WORKERS = 2  # lines asked at once; the Vertex quota of the project is unknown
_sleep = time.sleep

# The codes each request offers (its schema's enum): a case expecting another can never pass.
RENTAL_CODES = frozenset(allowed_categories(AccountPurpose.RENTAL))
PRIVATE_CODES = frozenset(HOUSEHOLD_MODEL_CODES)

# The rental account's categories by what they are, for "right group, wrong subcategory".
# The household codes take the taxonomy's group (mockup 10's groups); bank_fees and
# uncategorized are a group each.
RENTAL_GROUPS: Mapping[C, str] = {
    C.RENT_COLD: "rent",
    C.OPERATING_COSTS_PREPAYMENT: "rent",
    C.OPERATING_COSTS_SETTLEMENT: "rent",
    C.DEPOSIT_IN: "deposit",
    C.DEPOSIT_OUT: "deposit",
    C.OWNER_TRANSFER_IN: "owner_transfer",
    C.OWNER_TRANSFER_OUT: "owner_transfer",
    C.LOAN_INTEREST: "loan",
    C.LOAN_PRINCIPAL: "loan",
    C.LOAN_FEES: "loan",
    C.LOAN_DISBURSEMENT: "loan",
    C.HAUSGELD_UMLAGEFAEHIG: "hausgeld",
    C.HAUSGELD_VERWALTUNG: "hausgeld",
    C.HAUSGELD_RUECKLAGE: "hausgeld",
    C.PROPERTY_MANAGEMENT: "property_management",
    C.GRUNDSTEUER: "running_costs",
    C.INSURANCE: "running_costs",
    C.ELECTRICITY: "running_costs",
    C.REPAIRS: "upkeep",
    C.RENOVATION: "upkeep",
    C.PURCHASE_PRICE: "purchase",
    C.ACQUISITION_COST: "purchase",
    C.PROFESSIONAL_FEES: "professional_fees",
    C.OTHER_INCOME: "other",
    C.OTHER_EXPENSE: "other",
}

# services.matching._MATCHER_CATEGORIES, read lazily (the services import the jobs' world).
_GUARDED: frozenset[C] | None = None


def group_of(category: C) -> str:
    if category in RENTAL_GROUPS:
        return RENTAL_GROUPS[category]
    row = TAXONOMY.get(category)
    return row.group.value if row is not None else category.value


# --- Cases ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Case:
    id: str
    account: str  # rental | private
    input: Mapping[str, Any]  # the request's data without `similar`
    expected: C
    tier: str
    origin: str | None = None
    similar: Sequence[Any] = ()
    proposer: str | None = None  # the model whose answer came before (real lines)

    @property
    def private(self) -> bool:
        return self.account == PRIVATE

    @property
    def amount(self) -> Decimal:
        return Decimal(str(self.input["amount"]))

    def data(self, *, with_similar: bool) -> dict[str, Any]:
        return {**self.input, "similar": list(self.similar) if with_similar else []}


_INPUT_KEYS = {
    RENTAL: {"booking_date", "value_date", "amount", "counterparty_name", "purpose"}
    | {"booking_text", "iban_last4", "properties", "tenancies", "loans"},
    PRIVATE: {"booking_date", "value_date", "amount", "counterparty_name", "purpose"}
    | {"booking_text", "iban_last4", "account_kind"},
}


def case_from_json(raw: Mapping[str, Any]) -> Case:
    """One case, checked: an expected code the account's request does not offer, a missing
    input field or an unknown tier is a ValueError naming the case."""
    name = str(raw.get("id", "?"))
    account = raw.get("account")
    if account not in (RENTAL, PRIVATE):
        raise ValueError(f"case {name}: account must be rental or private")
    data = dict(raw.get("input") or {})
    similar = data.pop("similar", None)
    if similar is None:
        similar = raw.get("similar") or []
    missing = _INPUT_KEYS[account] - set(data)
    if missing:
        raise ValueError(f"case {name}: input lacks {', '.join(sorted(missing))}")
    try:
        expected = C(raw.get("expected"))
    except ValueError:
        raise ValueError(f"case {name}: unknown category") from None
    if expected not in (PRIVATE_CODES if account == PRIVATE else RENTAL_CODES):
        raise ValueError(f"case {name}: {expected.value} is not offered on a {account} line")
    tier = raw.get("tier")
    if tier not in TIERS:
        raise ValueError(f"case {name}: tier must be one of {', '.join(TIERS)}")
    origin = raw.get("origin")
    if origin is not None and origin not in ORIGINS:
        raise ValueError(f"case {name}: unknown origin")
    return Case(
        id=name,
        account=account,
        input=data,
        expected=expected,
        tier=tier,
        origin=origin,
        similar=tuple(similar),
        proposer=raw.get("proposer"),
    )


def load_cases(data: Mapping[str, Any]) -> list[Case]:
    if data.get("format") != FORMAT:
        raise ValueError(f"not a categorisation case file ({FORMAT})")
    cases = [case_from_json(raw) for raw in data.get("cases") or []]
    ids = [c.id for c in cases]
    if len(set(ids)) != len(ids):
        raise ValueError("case ids repeat")
    return cases


def load_file(path: Path) -> list[Case]:
    return load_cases(json.loads(path.read_text(encoding="utf-8")))


def select_cases(cases: Sequence[Case], *, limit: int | None, tier: str | None) -> list[Case]:
    """The cases a run asks: one tier, or all of them in tier order (synthetic, person,
    confirmed_ai; the file's order within a tier, which an export already spreads over
    categories), the first `limit`."""
    chosen = [c for c in cases if tier is None or c.tier == tier]
    chosen.sort(key=lambda c: TIERS.index(c.tier))
    return chosen if limit is None else chosen[:limit]


# --- Asking -----------------------------------------------------------------------------


@dataclass
class Usage:
    calls: int = 0
    hard_calls: int = 0
    failed_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    seconds: float = 0.0


@dataclass(frozen=True)
class Answer:
    case_id: str
    category: C | None  # the largest part's category; None: no usable answer
    parts: int = 0
    confidence: str | None = None
    auto_confirm: bool = False
    hard: bool = False  # the hard tier answered
    model: str | None = None
    failure: str | None = None


@dataclass(frozen=True)
class _Parsed:
    out: LlmMatchOutput
    drafts: list[AllocationDraft]
    model: str


@dataclass
class Run:
    """One provider's answers over the cases, its usage and why it stopped early, if it did."""

    provider: str
    answers: dict[str, Answer] = field(default_factory=dict)
    usage: Usage = field(default_factory=Usage)
    aborted: str | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _failures_in_a_row: int = 0


def _send(client: ModelClient, request: ModelRequest, run: Run, *, hard: bool):
    """One call, sent again after RETRY_WAITS on a retryable error (429, 5xx, a timeout; the
    job's retry table would send it again later). Only a refused or exhausted call counts
    toward ABORT_AFTER. The response, or the failure code."""
    prepared = client.prepare(request)
    for wait in (*RETRY_WAITS, None):
        started = time.monotonic()
        try:
            response = client.send(prepared)
        except ModelCallError as exc:
            with run._lock:
                run.usage.calls += 1
                run.usage.hard_calls += hard
                run.usage.failed_calls += 1
                run.usage.seconds += time.monotonic() - started
            if exc.retryable and wait is not None:
                _sleep(wait)
                continue
            with run._lock:
                run._failures_in_a_row += 1
                if run._failures_in_a_row >= ABORT_AFTER and run.aborted is None:
                    status = f" (HTTP {exc.status})" if exc.status else ""
                    run.aborted = (
                        f"{ABORT_AFTER} calls in a row failed, last {exc.error_code}{status}"
                    )
            return f"api:{exc.error_code}"
        with run._lock:
            run._failures_in_a_row = 0
            run.usage.calls += 1
            run.usage.hard_calls += hard
            run.usage.input_tokens += response.input_tokens or 0
            run.usage.output_tokens += response.output_tokens or 0
            run.usage.cache_read_tokens += response.cache_read_tokens or 0
            run.usage.seconds += time.monotonic() - started
        return response
    raise AssertionError("unreachable")  # pragma: no cover


def _ask(
    client: ModelClient,
    request: ModelRequest,
    amount: Decimal,
    run: Run,
    settings: Settings,
    *,
    hard: bool,
) -> "_Parsed | str":
    """The job's _with_one_retry: two answers at most; the parsed answer or a failure code."""
    model = tier_model(client.provider, settings, request.tier)
    code = "unparsable"
    for _ in range(2):
        if run.aborted:
            return "aborted"
        response = _send(client, request, run, hard=hard)
        if isinstance(response, str):
            return response
        if response.stop_reason in ("refusal", "max_tokens"):
            code = response.stop_reason
            continue
        try:
            out = parse_match(response.text)
        except ValueError:
            code = "unparsable"
            continue
        drafts = [AllocationDraft(amount=p.amount, category=p.category) for p in out.allocations]
        try:
            check_sum(amount, drafts)
        except RuleError:
            code = "sum_mismatch"
            continue
        return _Parsed(out, drafts, model)
    return code


def _guarded() -> frozenset[C]:
    global _GUARDED
    if _GUARDED is None:
        from hausbuch.services.matching import _MATCHER_CATEGORIES

        _GUARDED = frozenset(_MATCHER_CATEGORIES)
    return _GUARDED


def would_auto_confirm(drafts: Sequence[AllocationDraft], confidence: str) -> bool:
    """Whether the app would confirm this answer without a person, with the workspace's
    auto_accept_llm on: rules.review.route on a reconciled line, after services.matching's
    guard (a matcher-owned category or a split always goes to review)."""
    if len(drafts) > 1 or any(d.category in _guarded() for d in drafts):
        return False
    found = AllocationSet(
        transaction_id=UUID(int=0),
        allocations=list(drafts),
        method=AllocationMethod.LLM,
        confidence=LLM_CONFIDENCE[confidence],  # type: ignore[index]
    )
    decision = route(
        RoutingInput(
            import_status=ImportStatus.RECONCILED, auto_accept_llm=True, allocation_set=found
        )
    ).decision
    return decision is RoutingDecision.AUTO_CONFIRM


def _main_category(drafts: Sequence[AllocationDraft]) -> C:
    """The largest part's category (the first of equal parts): a split is scored by it."""
    return max(drafts, key=lambda d: abs(d.amount)).category


def answer_case(
    client: ModelClient, case: Case, settings: Settings, run: Run, *, with_similar: bool
) -> Answer:
    """One line as jobs.matching._categorize asks it: the first tier, then the hard tier once
    when that answer is ambiguous; when the hard tier gives nothing usable, the first answer
    stands."""
    build: Callable[..., ModelRequest] = (
        categorize_household_request if case.private else categorize_request
    )
    data = case.data(with_similar=with_similar)
    first = _ask(client, build(settings, data, hard=False), case.amount, run, settings, hard=False)
    if isinstance(first, str):
        return Answer(case.id, None, failure=first)
    parsed, hard = first, False
    if parsed.out.ambiguous:
        second = _ask(
            client, build(settings, data, hard=True), case.amount, run, settings, hard=True
        )
        if not isinstance(second, str):
            parsed, hard = second, True
    return Answer(
        case_id=case.id,
        category=_main_category(parsed.drafts),
        parts=len(parsed.drafts),
        confidence=parsed.out.confidence,
        auto_confirm=would_auto_confirm(parsed.drafts, parsed.out.confidence),
        hard=hard,
        model=parsed.model,
    )


def run_cases(
    client: ModelClient,
    cases: Sequence[Case],
    settings: Settings,
    *,
    with_similar: bool = False,
    workers: int = DEFAULT_WORKERS,
    progress: Callable[[int, int], None] | None = None,
) -> Run:
    """Every case once against one provider, `workers` lines at a time (each client serves
    threads: the SDK's, and GeminiVertexClient's token lock). Stops sending after ABORT_AFTER
    failed calls in a row; the cases not asked then count as unanswered."""
    run = Run(provider=client.provider)
    done = 0

    def one(case: Case) -> Answer:
        nonlocal done
        answer = answer_case(client, case, settings, run, with_similar=with_similar)
        with run._lock:
            run.answers[case.id] = answer
            done += 1
            if progress is not None:
                progress(done, len(cases))
        return answer

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        list(pool.map(one, cases))
    return run


# --- Scores -----------------------------------------------------------------------------


@dataclass
class Score:
    lines: int = 0
    exact: int = 0
    group: int = 0
    auto: int = 0
    auto_wrong: int = 0
    unanswered: int = 0

    def add(self, case: Case, answer: Answer | None) -> None:
        self.lines += 1
        if answer is None or answer.category is None:
            self.unanswered += 1
            return
        right = answer.category is case.expected
        self.exact += right
        self.group += right or group_of(answer.category) == group_of(case.expected)
        self.auto += answer.auto_confirm
        self.auto_wrong += answer.auto_confirm and not right


def slices(cases: Iterable[Case]) -> list[tuple[str, Callable[[Case], bool]]]:
    """Per tier present (never two tiers in one row): the tier, its rental and private lines,
    and for real lines each origin."""
    present = {c.tier for c in cases}
    found: list[tuple[str, Callable[[Case], bool]]] = []
    for tier in TIERS:
        if tier not in present:
            continue
        found.append((tier, lambda c, t=tier: c.tier == t))
        for account in (RENTAL, PRIVATE):
            found.append(
                (f"{tier} · {account}", lambda c, t=tier, a=account: c.tier == t and c.account == a)
            )
        for origin in ORIGINS:
            if tier != SYNTHETIC and any(c.tier == tier and c.origin == origin for c in cases):
                label = f"{tier} · {origin}"
                found.append((label, lambda c, t=tier, o=origin: c.tier == t and c.origin == o))
    return found


def score(cases: Sequence[Case], run: Run) -> list[tuple[str, Score]]:
    rows = []
    for label, keep in slices(cases):
        s = Score()
        for case in cases:
            if keep(case):
                s.add(case, run.answers.get(case.id))
        if s.lines:
            rows.append((label, s))
    return rows


def _share(part: int, whole: int) -> str:
    return f"{part} ({part * 100 / whole:.0f} %)" if whole else "-"


def models_line(provider: str, settings: Settings) -> str:
    def m(tier: str) -> str:
        return tier_model(provider, settings, tier)  # type: ignore[arg-type]

    return (
        f"rental {m('extract')} (ambiguous: {m('hard')}), "
        f"private {m('classify')} (ambiguous: {m('extract')})"
    )


def format_report(
    cases: Sequence[Case],
    runs: Sequence[tuple[str, Run]],
    settings: Settings,
    *,
    show: bool = False,
) -> str:
    """The table: per slice and provider the lines, exact, right group, would auto-confirm,
    auto-confirmed but wrong, no answer; then the models, the usage and (with `show`) each
    wrong answer by case id, expected and given category, never the line's text."""
    out = [
        "Categorisation eval (phase 10 §7.59, D672)",
        "  exact: right category; group: right group, wrong subcategory included; auto: would "
        "be confirmed without a person if auto_accept_llm were on; auto+wrong: of those, wrong",
        "",
        f"  {'slice':<26} {'provider':<14} {'lines':>5}  {'exact':>10}  {'group':>10}  "
        f"{'auto':>5}  {'auto+wrong':>10}  {'no answer':>9}",
    ]
    for label, run in runs:
        for name, s in score(cases, run):
            out.append(
                f"  {name:<26} {label:<14} {s.lines:>5}  {_share(s.exact, s.lines):>10}  "
                f"{_share(s.group, s.lines):>10}  {s.auto:>5}  {s.auto_wrong:>10}  "
                f"{s.unanswered:>9}"
            )
    out.append("")
    for label, run in runs:
        u = run.usage
        hard = sum(1 for a in run.answers.values() if a.hard)
        out.append(f"  {label}: {models_line(run.provider, settings)}")
        out.append(
            f"    {u.calls} calls ({u.hard_calls} on the ambiguous tier, {hard} answers from it; "
            f"{u.failed_calls} failed), {u.input_tokens} in ({u.cache_read_tokens} from the "
            f"cache) / {u.output_tokens} out tokens, {u.seconds:.0f} s of calls"
        )
        if run.aborted:
            out.append(f"    STOPPED: {run.aborted}")
    if show:
        by_id = {c.id: c for c in cases}
        for label, run in runs:
            out.append(f"\n  {label}, wrong or unanswered:")
            for case_id, answer in sorted(run.answers.items()):
                case = by_id[case_id]
                if answer.category is case.expected:
                    continue
                got = answer.category.value if answer.category else f"({answer.failure})"
                flag = " AUTO" if answer.auto_confirm else ""
                out.append(
                    f"    {case_id} [{case.tier}, {case.account}] expected "
                    f"{case.expected.value}, got {got} ({answer.confidence}){flag}"
                )
    return "\n".join(out) + "\n"


# --- Estimate (no call) -------------------------------------------------------------------

CHARS_PER_TOKEN = 3.5  # German prompt text, JSON; a rough figure, not a tokenizer
OUTPUT_TOKENS_PER_CALL = 400  # the JSON answer (~150) and low-effort thinking; a guess


def estimate(cases: Sequence[Case], settings: Settings, *, with_similar: bool = False) -> str:
    """What a run would send, from the requests' own sizes: per account the lines and the
    input tokens per call (system prompt, output schema and the line), and the total; no
    retry or ambiguous second call counted."""
    lines = []
    total_in = 0
    for account in (RENTAL, PRIVATE):
        chosen = [c for c in cases if c.account == account]
        if not chosen:
            continue
        build = categorize_household_request if account == PRIVATE else categorize_request
        sizes = []
        for case in chosen:
            request = build(settings, case.data(with_similar=with_similar), hard=False)
            chars = len(request.system) + len(json.dumps(request.output_schema))
            chars += sum(len(block.get("text", "")) for block in request.content)
            sizes.append(chars / CHARS_PER_TOKEN)
        per_call = sum(sizes) / len(sizes)
        total_in += int(sum(sizes))
        lines.append(f"  {account}: {len(chosen)} lines, about {per_call:.0f} input tokens a call")
    calls = len(cases)
    lines.append(
        f"  per provider: about {total_in} input / {calls * OUTPUT_TOKENS_PER_CALL} output "
        f"tokens for {calls} calls (Claude reads the system prompt from its cache after the "
        "first call of each prompt; ambiguous answers add a call each)"
    )
    return "\n".join(lines) + "\n"
