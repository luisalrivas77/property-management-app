"""Recurring payments detected by code (docs/phases/phase-10.md §7.9 (b), D296). Fixture:
tests/fixtures/phase10/recurring.yaml.

Pure: no I/O, nothing stored. Outside rules/health/ and rules/plan/, so
services.health.rule_version() does not change with it.

- **Input**: the household's confirmed private lines the household month counts as spending
  (D232), each with its payee and purpose; cash withdrawals (hh_cash) and money in are left
  out here.
- **One payee** as rules.matching.same_payee recognises it (D160 (4)): a PayPal merchant and
  its card line are one. The lines are grouped by that relation and its transitive closure;
  a group's key is the shortest rules.matching.payee_key among its lines, ties alphabetical.
- **One payee in another text** (phase 10 §7.51 point 2, D652; fixture cases from
  paypal_pdf_text_one_series on): those groups are joined further when two of their texts
  differ only by what a bank or card network adds around the merchant (_spelling_keys): a
  PayPal number (10 digits or more) and what follows it after a payment service's merchant,
  a word split by a PDF statement's line wrap (the letters compared without spaces), and a
  card network's leading 8-character reference code (letters and digits, upper case; dropped
  only when the text after it is another text of the data, so „KAUFLAND DUESSELDORF“ keeps its
  first word). rules.matching (same_payee, payee_key) is unchanged for booking proposals and
  learned rules. A joined group's series is found on all its lines; a group of today's
  grouping none of whose lines that series holds keeps its own series (two subscriptions of
  one merchant at clearly different amounts, D296's band keeping them apart), so the keys of
  one joined group's series are always different texts. A text joined only by dropping its
  card code never keys a series that holds another text (_series_key: the key stays the
  merchant's, never „PCAR“ of „PCAR5G9J ALDI …“). A series' label is its newest
  payment's, a service's merchant cut before its PayPal number, and of the texts that are the
  same letters the one with the fewest words („Microsoft Payments“, not „Microso ft
  Payments“). The AI's and the `mark` series below read the same joined groups, so a person's
  „Abo“ on a payee's changed text makes no second series beside the code's.
- **Intervals**: monthly at least 3 payments with every gap 25–35 days, quarterly at least 3
  with gaps of 80–100, yearly at least 2 with gaps of 350–380, tried in that order. A payee
  paid more often (a supermarket) fails every gap and is no series.
- **The amount band**: a payment more than 25 % from the group's median amount is not part
  of the series (a doctor's 480 € bill among 40 € ones) — apart from a price change: the
  newest payments at one amount (monthly the last two, quarterly and yearly the last one),
  at least 0.50 € from the amount before them, stay in the series even outside the band.
- **A late-month catch-up pair** (29 Dec 2026): in a monthly series with at least two regular
  gaps (25–35 days), at most one unbridged missed-month catch-up pair keeps the series alive —
  a gap of 50–70 days (two monthly intervals) immediately followed within 0–24 days by a second
  in-band payment (at most 75 days after the pre-gap payment), so both months were actually
  paid (e.g. November's utility installment paid late on 22 Dec alongside December's on 29 Dec,
  or a same-day double debit). Both payments stay in the series, and the immediately following
  monthly payment fits if it lands 25–35 days after either payment of the pair (e.g. returning
  to the usual 22nd/23rd in January). A third payment within 0–24 days of both payments of the
  pair (a 3-payment burst or same-day triple debit) is rejected, never silently dropped. A bare
  60-day gap without a catch-up twin still fails, as do two catch-up pairs or weekly/irregular
  shopping.
- **A charge off the cadence** (phase 10 §7.51 point 3, D653, Luis 12 Dec 2026): in a monthly
  series, a payment within the band dated less than 25 days (the lower gap) after the series'
  previous payment (a prorated upgrade charge) is no payment of the series: it stays ordinary
  spending of its month, and the next payment's gap counts from the series' previous payment.
  At most one such payment per series; with more (a payee paid weekly) none is left out, so a
  supermarket still fails every gap. A regular charge at a new amount afterwards is a price
  change as below.
- **A rise at once** (D653 amended 12 Dec 2026, orchestrator decision; fixture cases
  monthly_price_changes, upgrade_then_new_price, newest_rise_*): in a monthly series the
  payee's newest payment, dated 25–35 days after the series' previous payment and at least
  0.50 € above its amount, within the band or not, is a price change at once (it joins the
  series; `change` = it − that amount, `since` its month); a lower or equal one still needs
  two. A switch to yearly is tested first and wins. Once a later payment comes back to the
  old amount the rise is no longer the newest and the rules above apply again: a payment
  outside the band that lies on the cadence (25–35 days after the series' previous payment
  and before its next) bridges that gap without being a payment of the series.
- **A price change**: those newest payments; `change` = new − old, `since` = the month of
  the first payment at the new amount. yearly_total = the newest amount × 12, 4 or 1.
- **State** (D296 amended 24 Nov 2026, Luis): missed = (today − last payment) in days ÷ the
  interval's upper gap, rounded down; 3 or more left out of every list. Below that
  `maybe_ended` when missed ≥ 1 and the account of the newest payment has a line dated after
  last payment + upper gap (its reach: the newest of the lines given on it and
  `accounts_through`, any line, whatever its sign or code), else `active`: a card whose
  statement is not in yet makes nothing look ended.
- **A switch to yearly** (D296 amended 24 Nov 2026): a monthly series' newest payment L
  (amount a) followed among the group's lines by exactly one payment P with 8a ≤ P ≤ 13a
  dated 1–70 days after L, and by no payment within 25 % of a after L, is one yearly series:
  its payments the monthly ones plus P, last amount and yearly total P's, no price change,
  missed and state from P with the yearly gap; its key and label the monthly payments'.
- **„Kein Abo“**: the newest answer per (key, interval) decides, for a switched series the
  newest across monthly and yearly; `hidden` lists the series under `hidden`, `shown` (or
  none) under `series`; an answer matching no series is ignored, so a changed payee key shows
  the series again (a failure that shows, never one that hides).
- **The AI's subscriptions** (phase 10 §7.18 (f) 3, D335; spending_kind.yaml `series_cases`):
  a payee's payments whose newest judgement is `subscription` at its threshold (rules/health/
  one_offs.counts), with an interval, and that no series of the code holds, are one series of
  source `ai` per interval: its key `_key` of those payments (so the code's series, once found
  on them, has the same key and replaces it: an AI series whose (key, interval) a code series
  has, or one of whose payments a code series holds or left out off its cadence (D653: the
  upgrade charge is never a second series), is dropped); its newest payment's amount (a
  monthly one's newest on the cadence, D653 amended 12 Dec 2026: a payment less than 25 days
  after the previous one kept sets neither amount nor label, it is still held),
  yearly_total that × 12, 4 or 1 (the monthly amount ÷ 1, 3, 12 to the cent half-up, as the
  Budget reads it); missed and state as above from its newest payment, left out after three
  missed intervals; `payments` how many it holds, also one („erst 1 Zahlung“). Only the
  judged payments are held, so a payee with a subscription and other purchases (a shop's
  membership) keeps its purchases out. „Ja, ein Abo“ (amended 5 Dec 2026): a payment whose
  `subscription` judgement (any confidence) has a newest `shown` on its own payee key and the
  judgement's interval counts as at its threshold, so a person's yes on „Ein Abo?“ makes the
  series; a newer `hidden` ends that. Another kind is never lifted, so a shop's membership
  answered „Ja, ein Abo“ keeps its purchases out too.
  „Kein Abo“ (`hidden`) is the newest answer on (key,
  interval); a hidden AI series holds no payment (the AI's `subscription` then counts the
  payments regular, rules/health/one_offs step 5).
- **„Abo“ on a payee** (phase 10 §7.35 (a), D456–D461; fixture payee_subscription.yaml): the
  payee answer that counts for a payment (`PayeeAnswers.counting`, D458) is the newest one whose
  key is the payment's payee (rules.matching.same_words) and whose amount is none or what was
  paid. A payment whose counting answer is `payee_subscription` is covered. Per payee group the
  covered payments form one series of source `mark`: its key `_key` of them, its interval
  (D460) that of the newest `subscription` judgement among them, else from their gaps (the
  median gap in days: up to 45 monthly, up to 135 quarterly, else yearly), else monthly for one
  payment; newest amount, yearly_total, missed, state and left out as an AI series. An AI series
  of the group's other payments on the same key and interval joins it; the AI never decides a
  covered payment. Listed only while no series of the code holds a payment of the group (the
  code's series stands then, and the covered payments are still held). A series answer on a
  `mark` series counts only when stored after its newest covering `payee_subscription` (D461,
  `at`), so „Abo“ again shows a series answered „Kein Abo“ before; a `mark` series answered
  „Kein Abo“ or „Abo beendet“ holds no payment.
- **„Kein Abo“ and „Läuft noch“ on a series the code found** (phase 10 §7.29 (b), D391,
  D392; fixture recurring.yaml): `not_subscription` hides a series as `hidden` does (it is
  listed under `hidden`, flagged `not_subscription`, and counts as hidden wherever `hidden`
  does), while `hidden` there stays „Abo beendet“. `running` lists the series as `shown` does;
  while it is the newest answer, given on day A on or after the newest payment, and the series
  has missed no more intervals today than on A ((A − last payment) in days ÷ the upper gap,
  rounded down), a `maybe_ended` series reads `active`: the panel asks again at the next miss.
"""

import re
from bisect import bisect_left
from collections.abc import Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache
from statistics import median
from uuid import UUID

from hausbuch.rules.budget.budget import is_spending
from hausbuch.rules.health.one_offs import KindJudged, counts
from hausbuch.rules.matching import BRAND_WORD_MIN, Payee, payee, payee_words, same_words
from hausbuch.schemas.allocation import AllocationCategory
from hausbuch.schemas.health import GroupPayment
from hausbuch.schemas.recurring import (
    HIDING_ANSWERS,
    RecurringInterval,
    RecurringPayments,
    RecurringSeries,
    RecurringState,
    SeriesSource,
    SpendingJudgementKind,
    SpendingMarkAnswer,
)

ZERO = Decimal("0.00")
BAND = Decimal("0.25")
MIN_CHANGE = Decimal("0.50")
YEARLY_HISTORY_DAYS = 350
LEFT_OUT_AFTER = 3  # missed intervals
MAYBE_ENDED_AT = 1  # and the account's lines reach past the due day (D296 amended)
SWITCH_MIN, SWITCH_MAX = 8, 13  # a yearly payment, × the monthly amount
SWITCH_GAPS = 2  # within two monthly upper gaps after the last monthly payment


@dataclass(frozen=True)
class Rhythm:
    interval: RecurringInterval
    min_payments: int
    min_gap: int
    max_gap: int
    per_year: int
    change_run: int  # the newest payments at one amount that make a price change


MONTHLY = Rhythm(RecurringInterval.MONTHLY, 3, 25, 35, 12, 2)
QUARTERLY = Rhythm(RecurringInterval.QUARTERLY, 3, 80, 100, 4, 1)
YEARLY = Rhythm(RecurringInterval.YEARLY, 2, 350, 380, 1, 1)
RHYTHMS = (MONTHLY, QUARTERLY, YEARLY)
RHYTHM_OF = {r.interval: r for r in RHYTHMS}


@dataclass(frozen=True)
class SpendingLine:
    """One confirmed private allocation, its amount signed as booked (money out negative)
    and its code as the household month counts it (D234's recode applied)."""

    allocation_id: UUID
    transaction_id: UUID
    account_id: UUID
    account_label: str
    booked_on: date
    payee: str | None
    purpose: str | None
    category: AllocationCategory
    amount: Decimal

    def payment(self) -> GroupPayment:
        """The line for a panel, what was paid positive."""
        return GroupPayment(
            allocation_id=self.allocation_id,
            transaction_id=self.transaction_id,
            account_id=self.account_id,
            account_label=self.account_label,
            booked_on=self.booked_on,
            payee=self.payee,
            purpose=self.purpose or "",
            category=self.category,
            amount=-self.amount,
        )


@dataclass(frozen=True)
class SeriesMark:
    """A stored answer on a series, in the order stored; `on` the Berlin day it was given
    (read for `running` only, §7.29 (b))."""

    key: str
    interval: RecurringInterval
    answer: SpendingMarkAnswer
    on: date | None = None
    # when it was stored (`created_at`): a `mark` series reads only the answers after its „Abo“
    # (D461); None counts as before every „Abo“
    at: datetime | None = None


@dataclass(frozen=True)
class PayeeAnswer:
    """A stored answer on a payee (phase 10 §7.18 (g), §7.35 (a)): `payee_regular`,
    `payee_auto` or `payee_subscription` on its key, `amount` (what was paid, positive) when it
    covers the payments of one amount only (D457), in the order stored."""

    key: str
    answer: SpendingMarkAnswer
    amount: Decimal | None = None
    at: datetime | None = None


@dataclass(frozen=True)
class SeriesJudged:
    """A payment's newest judgement as an AI series reads it (phase 10 D335)."""

    kind: SpendingJudgementKind
    confidence: Decimal
    interval: RecurringInterval | None
    reason: str

    def counts(self) -> bool:
        return counts(KindJudged(self.kind, self.confidence))


@dataclass(frozen=True)
class Found:
    """A series before its marks: every state, the left-out ones included."""

    key: str
    label: str
    rhythm: Rhythm
    lines: tuple[SpendingLine, ...]  # oldest first
    missed: int
    change: Decimal | None
    since: str | None
    switched: bool = False  # a monthly series switched to yearly (D296 amended)
    source: SeriesSource = SeriesSource.CODE
    reason: str | None = None  # an AI series (D335): its newest payment's reason
    marked_at: datetime | None = None  # a `mark` series (D461): its newest covering „Abo“
    # D653: the payment a code series left out for coming too soon after its previous one
    left_out: tuple[UUID, ...] = ()

    @property
    def last(self) -> SpendingLine:
        return self.lines[-1]

    @property
    def listed(self) -> bool:
        return self.missed < LEFT_OUT_AFTER


def counted(line: SpendingLine) -> bool:
    """Whether a line can be part of a series: money out the household month counts as
    spending, cash withdrawals left out."""
    return (
        line.amount < 0
        and line.category is not AllocationCategory.HH_CASH
        and is_spending(line.category)
    )


@lru_cache(maxsize=4096)
def _payee(name: str | None, purpose: str | None) -> Payee:
    """rules.matching.payee, read once per spelling: payee_groups compares every pair of
    spellings, and _key and _label read the payee again (pure, so a cache changes no answer)."""
    return payee(name, purpose)


def payee_groups(lines: Iterable[SpendingLine]) -> list[list[SpendingLine]]:
    """The lines grouped by one payee (same_payee, closed transitively), each group oldest
    first. A line without a payee key is in no group. Two spellings are compared on their
    words (same_words), which is same_payee on the lines that carry them."""
    by_words: dict[tuple[str, ...], list[SpendingLine]] = {}
    for line in lines:
        words = _payee(line.payee, line.purpose).words
        if not words:
            continue
        by_words.setdefault(words, []).append(line)
    keys = list(by_words)
    parent = list(range(len(keys)))
    firsts: dict[str, list[int]] = {}
    for i, words in enumerate(keys):
        firsts.setdefault(words[0], []).append(i)
    ordered = sorted(firsts)

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(keys):
        for j in _related(keys, i, firsts, ordered):
            if root(i) != root(j) and same_words(a, keys[j]):
                parent[root(j)] = root(i)
    groups: dict[int, list[SpendingLine]] = {}
    for i, words in enumerate(keys):
        groups.setdefault(root(i), []).extend(by_words[words])
    return [
        sorted(g, key=lambda li: (li.booked_on, str(li.allocation_id))) for g in groups.values()
    ]


def _related(
    keys: Sequence[tuple[str, ...]],
    i: int,
    firsts: Mapping[str, list[int]],
    ordered: Sequence[str] | None = None,
) -> list[int]:
    """The spellings after `keys[i]` that same_words may join to it, ascending: those whose
    first word starts keys[i]'s first word or is started by it. Every case of
    rules.matching._identity needs that (the same words, a word prefix, the same first two or
    three words, one first word starting the other, the same first word), so the pairs left
    out are never one payee and the groups are the ones every pair would give (phase 10
    §7.29 (d): GET /household/recurring compared every pair of about 300 spellings).

    Phase 10 §7.32 (c), D414: found without testing every first word (`ordered`: `firsts`'
    words sorted): a word that keys[i]'s first word starts with is one of its prefixes (the
    empty one included), and the words that start with it are one run of the sorted words
    from it on, so the same set as testing each word both ways."""
    first = keys[i][0]
    if ordered is None:
        ordered = sorted(firsts)
    found: set[int] = set()
    for n in range(len(first) + 1):
        indices = firsts.get(first[:n])
        if indices:
            found.update(j for j in indices if j > i)
    at = bisect_left(ordered, first)
    while at < len(ordered) and ordered[at].startswith(first):
        found.update(j for j in firsts[ordered[at]] if j > i)
        at += 1
    return sorted(found)


_PAYPAL_NUMBER = re.compile(r"\d{10,}")  # D652: PayPal's transaction number after a merchant
_CARD_CODE = re.compile(r"[A-Z0-9]{8}")  # D652: a card network's leading reference code


def _merchant_shown(found: Payee) -> str | None:
    """A payment service's merchant up to its PayPal number (D652: DKB's PDF statement prints
    „DisneyPlus 1054598202156 5ZYJ225B9W7VW“), else as read; None for no service merchant."""
    if found.merchant is None:
        return None
    tokens = found.merchant.split()
    for i, token in enumerate(tokens):
        if _PAYPAL_NUMBER.fullmatch(token):
            cut = " ".join(tokens[:i])
            return cut if payee_words(cut) else found.merchant
    return found.merchant


def _squeezed(text: str) -> str:
    return "".join(payee_words(text))


@lru_cache(maxsize=4096)
def _spelling_keys(name: str | None, purpose: str | None) -> tuple[str, tuple[str, ...] | None]:
    """D652: what one text of a payee is joined on, its letters without spaces (a word split by
    a line wrap the same), and the payee's words after a leading card reference code (a token
    of eight upper-case letters and digits, „BDXBFXTP“, which rules.matching drops only with
    two digits), or None."""
    found = _payee(name, purpose)
    shown = _merchant_shown(found)
    key = _squeezed(shown) if shown is not None else "".join(found.words)
    other: tuple[str, ...] | None = None
    first, _, rest = (name or "").strip().partition(" ")
    if rest and _CARD_CODE.fullmatch(first):
        other = _payee(rest, purpose).words or None
    return key, other


def _code_text(
    other: tuple[str, ...], owner: Mapping[str, int], texts: Mapping[tuple[str, ...], int]
) -> int | None:
    """The group of the text a code-led text is once its code is dropped (D652): the same
    letters, else a text whose words start it (two words or more, or one of BRAND_WORD_MIN
    letters, as rules.matching's strong prefix: an address after the merchant)."""
    if "".join(other) in owner:
        return owner["".join(other)]
    for n in range(len(other), 0, -1):
        start = other[:n]
        if (n >= 2 or len(start[0]) >= BRAND_WORD_MIN) and start in texts:
            return texts[start]
    return None


def series_groups(lines: Iterable[SpendingLine]) -> list[list[list[SpendingLine]]]:
    """payee_groups joined further by D652 (see the module): each joined group as the groups
    of payee_groups it holds, in their order. Two groups are joined when a text of one has the
    letters of a text of the other, or does once its leading card reference code is dropped,
    or then starts with the other's words."""
    groups = payee_groups(lines)
    parent = list(range(len(groups)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(i: int, j: int) -> None:
        a, b = root(i), root(j)
        if a != b:
            parent[max(a, b)] = min(a, b)

    owner: dict[str, int] = {}
    texts: dict[tuple[str, ...], int] = {}
    codes: list[tuple[int, tuple[str, ...]]] = []
    for i, group in enumerate(groups):
        for name, purpose in {(li.payee, li.purpose) for li in group}:
            key, other = _spelling_keys(name, purpose)
            if key in owner:
                join(i, owner[key])
            else:
                owner[key] = i
            texts.setdefault(_payee(name, purpose).words, i)
            if other is not None:
                codes.append((i, other))
    for i, other in codes:
        j = _code_text(other, owner, texts)
        if j is not None:
            join(i, j)
    out: dict[int, list[list[SpendingLine]]] = {}
    for i, group in enumerate(groups):
        out.setdefault(root(i), []).append(group)
    return list(out.values())


_NO_ID = UUID(int=0)


def joined_payees(texts: Sequence[tuple[str | None, str | None]]) -> list[int | None]:
    """Phase 10 §7.54, D657: per text (a payee and its purpose), the index of the joined payee
    group series_groups puts it in among these texts (D652), None for a text without a payee
    key; two texts are one payee exactly when their indices are equal."""
    lines = [
        SpendingLine(
            allocation_id=UUID(int=i + 1),
            transaction_id=_NO_ID,
            account_id=_NO_ID,
            account_label="",
            booked_on=date.min,
            payee=name,
            purpose=purpose,
            category=AllocationCategory.HH_OTHER,
            amount=-Decimal(1),
        )
        for i, (name, purpose) in enumerate(texts)
    ]
    out: list[int | None] = [None] * len(lines)
    for n, joined in enumerate(series_groups(lines)):
        for group in joined:
            for line in group:
                out[line.allocation_id.int - 1] = n
    return out


def payee_key(name: str | None, purpose: str | None) -> str | None:
    """A text's payee key (rules.matching.payee_key's words, upper case), None for a text
    without one: what a series' key and a member of a PayeeGroup are made of."""
    return " ".join(_payee(name, purpose).words) or None


@dataclass(frozen=True)
class PayeeGroup:
    """Phase 10 §7.55 3, D660: one joined payee group of D652 as a name is stored on it. `key`
    the group's key (its series key over all its lines, the merchant's words); `members` every
    payee key of its texts (a series' key is one of them, so a series finds its group; a name
    stored under a key that is a member names the group, so a key that changes with a new
    text keeps its name); `label` its newest payment's label; `texts` its distinct bank texts
    (payee, purpose), newest first, at most TEXTS_SHOWN, and `category` its newest payment's
    code, for the AI's suggestion."""

    key: str
    members: frozenset[str]
    label: str
    texts: tuple[tuple[str | None, str | None], ...]
    category: AllocationCategory


TEXTS_SHOWN = 3


def payee_group_list(
    lines: Iterable[SpendingLine], groups: "Groups | None" = None
) -> list[PayeeGroup]:
    """The joined payee groups of the counted lines (D652, as the series read them), in the
    order series_groups gives them; `groups` the lines' _counted_groups when the caller has
    them."""
    out = []
    for joined in _counted_groups(lines) if groups is None else groups:
        held = sorted(
            (li for g in joined for li in g), key=lambda li: (li.booked_on, str(li.allocation_id))
        )
        texts: list[tuple[str | None, str | None]] = []
        for line in reversed(held):
            text = (line.payee, line.purpose)
            if text not in texts:
                texts.append(text)
            if len(texts) == TEXTS_SHOWN:
                break
        members = frozenset(k for li in held if (k := payee_key(li.payee, li.purpose)))
        out.append(
            PayeeGroup(
                key=_series_key(held),
                members=members,
                label=_series_label(held),
                texts=tuple(texts),
                category=held[-1].category,
            )
        )
    return out


def _key(lines: Sequence[SpendingLine]) -> str:
    keys = {" ".join(_payee(li.payee, li.purpose).words) for li in lines}
    return min((k for k in keys if k), key=lambda k: (len(k), k))


def _series_key(lines: Sequence[SpendingLine]) -> str:
    """A code series' key, _key of its payments, without a text the series holds only by
    dropping its leading card code (D652: „PCAR5G9J MUSIKBOX …“, which rules.matching reads as
    PCAR, or „BDXBFXTP ANTHROPIC* …“), unless every payment's is one: a joined series keeps
    its merchant's key, never a piece of a card code."""
    owner = {_spelling_keys(li.payee, li.purpose)[0]: 0 for li in lines}
    texts = {_payee(li.payee, li.purpose).words: 0 for li in lines}

    def code_led(line: SpendingLine) -> bool:
        other = _spelling_keys(line.payee, line.purpose)[1]
        return (
            other is not None
            and other != _payee(line.payee, line.purpose).words
            and _code_text(other, owner, texts) is not None
        )

    plain = [li for li in lines if not code_led(li)]
    return _key(plain or lines)


def _label(line: SpendingLine) -> str:
    """The name the card shows: a payment service's merchant up to its PayPal number, else the
    payee as printed."""
    found = _payee(line.payee, line.purpose)
    return _merchant_shown(found) or (line.payee or "").strip() or " ".join(found.words)


def _series_label(lines: Sequence[SpendingLine]) -> str:
    """A code series' label (D652): of its payments whose text has the newest one's letters,
    the newest label with the fewest words, so a word split by a PDF's line wrap is shown
    whole when another payment prints it whole."""
    newest = lines[-1]
    key = _spelling_keys(newest.payee, newest.purpose)[0]
    best = _label(newest)
    for line in reversed(lines[:-1]):
        if _spelling_keys(line.payee, line.purpose)[0] != key:
            continue
        label = _label(line)
        if len(label.split()) < len(best.split()):
            best = label
    return best


def _trailing_run(lines: Sequence[SpendingLine]) -> int:
    newest = lines[-1].amount
    run = 0
    for line in reversed(lines):
        if line.amount != newest:
            break
        run += 1
    return run


def _price_change(lines: Sequence[SpendingLine], rhythm: Rhythm) -> tuple[Decimal, str] | None:
    """(new − old, the month of the first payment at the new amount) when the newest
    `change_run` payments or more are at one amount at least MIN_CHANGE from the one before."""
    run = _trailing_run(lines)
    if run < rhythm.change_run or run >= len(lines):
        return None
    new, old = -lines[-1].amount, -lines[-1 - run].amount
    if abs(new - old) < MIN_CHANGE:
        return None
    first = lines[-run].booked_on
    return new - old, f"{first.year:04d}-{first.month:02d}"


def _newest_rise(
    group: Sequence[SpendingLine], kept: list[SpendingLine]
) -> tuple[list[SpendingLine], tuple[Decimal, str]] | None:
    """D653 amended 12 Dec 2026 (see the module): the payee's newest payment, 25-35 days after
    the series' previous payment and at least MIN_CHANGE above it, in the band or not: the
    series' payments with it and (new − old, its month); else None."""
    newest = group[-1]
    if kept[-1] is newest:
        if len(kept) < 2:
            return None
        before, out = kept[-2], kept
    else:
        before, out = kept[-1], [*kept, newest]
    gap = (newest.booked_on - before.booked_on).days
    new, old = -newest.amount, -before.amount
    if not MONTHLY.min_gap <= gap <= MONTHLY.max_gap or new - old < MIN_CHANGE:
        return None
    return out, (new - old, f"{newest.booked_on.year:04d}-{newest.booked_on.month:02d}")


def _is_bridged(a: date, b: date, bridges: Sequence[SpendingLine]) -> bool:
    return any(
        MONTHLY.min_gap <= (c.booked_on - a).days <= MONTHLY.max_gap
        and MONTHLY.min_gap <= (b - c.booked_on).days <= MONTHLY.max_gap
        for c in bridges
    )


def _in_rhythm(
    lines: Sequence[SpendingLine], rhythm: Rhythm, bridges: Sequence[SpendingLine] = ()
) -> bool:
    """Every gap within the rhythm's; with `bridges` (the group's payments outside the series,
    monthly only, D653 amended) a gap also holds when one of them lies on the cadence inside it
    (both its gaps within the rhythm's): a payment at another amount in the month of the
    cadence keeps the series going without being its payment.

    For monthly series, at most `CATCHUP_MAX` unbridged missed-month catch-up pair (a 50–70 day
    gap immediately followed within 0–24 days by a second in-band payment at most 75 days after
    the pre-gap payment) is tolerated provided the series has at least `MONTHLY.min_payments - 1`
    regular gaps. The payment immediately following the catch-up pair may anchor 25–35 days
    after either payment of the pair."""
    if len(lines) < rhythm.min_payments:
        return False

    def fits(a: date, b: date) -> bool:
        return rhythm.min_gap <= (b - a).days <= rhythm.max_gap

    if rhythm is not MONTHLY:
        return all(fits(a.booked_on, b.booked_on) for a, b in zip(lines, lines[1:], strict=False))

    regular_gaps = 0
    catchups = 0
    pair_first: date | None = None
    i = 0
    last = len(lines) - 1
    while i < last:
        a = lines[i].booked_on
        b = lines[i + 1].booked_on
        gap = (b - a).days
        if fits(a, b) or (pair_first is not None and b > a and fits(pair_first, b)):
            regular_gaps += 1
            pair_first = None
            i += 1
        elif _is_bridged(a, b, bridges):
            regular_gaps += 2
            pair_first = None
            i += 1
        elif pair_first is None and CATCHUP_GAP_MIN <= gap <= CATCHUP_GAP_MAX and i + 2 <= last:
            c = lines[i + 2].booked_on
            if 0 <= (c - b).days < MONTHLY.min_gap and (c - a).days <= CATCHUP_PAIR_SPAN_MAX:
                catchups += 1
                if catchups > CATCHUP_MAX:
                    return False
                pair_first = b
                i += 2
                continue
            return False
        else:
            return False
    return regular_gaps >= MONTHLY.min_payments - 1


def _series(
    group: Sequence[SpendingLine], rhythm: Rhythm
) -> tuple[list[SpendingLine], tuple[UUID, ...]] | None:
    """The group's payments that form a series at `rhythm`, else None: those within the band
    of the group's median amount, plus the newest run of a price change; with the payment left
    out off the cadence (D653), if any."""
    middle = median([-li.amount for li in group])
    low, high = middle * (1 - BAND), middle * (1 + BAND)
    run = _trailing_run(group)
    keep_run = run >= rhythm.change_run and run < len(group)
    if keep_run:
        new, old = -group[-1].amount, -group[-1 - run].amount
        keep_run = abs(new - old) >= MIN_CHANGE
    tail = set(range(len(group) - run, len(group))) if keep_run else set()
    kept = [li for i, li in enumerate(group) if low <= -li.amount <= high or i in tail]
    banded = kept
    banded_ids = {li.allocation_id for li in banded}
    bridges = (
        [li for li in group if li.allocation_id not in banded_ids and not low <= -li.amount <= high]
        if rhythm is MONTHLY
        else []
    )
    if rhythm is MONTHLY:
        kept = _on_cadence(kept, bridges)
    if not _in_rhythm(kept, rhythm, bridges):
        return None
    on = {li.allocation_id for li in kept}
    return kept, tuple(li.allocation_id for li in banded if li.allocation_id not in on)


OFF_CADENCE_MAX = 1  # D653: payments a monthly series leaves out for coming too soon
CATCHUP_GAP_MIN = 2 * MONTHLY.min_gap  # 50 days: one missed monthly interval
CATCHUP_GAP_MAX = 2 * MONTHLY.max_gap  # 70 days: one missed monthly interval
CATCHUP_PAIR_SPAN_MAX = 2 * MONTHLY.max_gap + 5  # 75 days: pre-gap to catch-up twin
CATCHUP_MAX = 1  # at most one missed/late-month catch-up per monthly series


def _on_cadence(
    kept: list[SpendingLine], bridges: Sequence[SpendingLine] = ()
) -> list[SpendingLine]:
    """D653 (see the module): drop at most one payment dated less than the monthly lower gap
    after an on-time previous payment (prorated upgrade charge). A payment that immediately
    follows an unbridged missed-month double gap (50–70 days) within 0–24 days (and <= 75 days
    after the pre-gap payment) is a catch-up twin for that missed month and stays in the series.
    The payment immediately after a catch-up pair may anchor 25–35 days after either payment of
    the pair; a third payment within 0–24 days of both payments of the pair is NOT dropped
    (bursts fail `_in_rhythm`)."""
    out: list[SpendingLine] = []
    pair_first_by_idx: dict[int, date] = {}
    dropped = 0
    for line in kept:
        if out and (line.booked_on - out[-1].booked_on).days < MONTHLY.min_gap:
            last_idx = len(out) - 1
            if last_idx in pair_first_by_idx:
                pair_first = pair_first_by_idx[last_idx]
                if (
                    line.booked_on > out[-1].booked_on
                    and MONTHLY.min_gap <= (line.booked_on - pair_first).days <= MONTHLY.max_gap
                ):
                    out.append(line)
                    continue
                # A 3rd rapid payment (< 25d after both payments of the pair) is a burst, not D653.
                return kept
            is_catchup_twin = (
                len(out) >= 2
                and CATCHUP_GAP_MIN
                <= (out[-1].booked_on - out[-2].booked_on).days
                <= CATCHUP_GAP_MAX
                and (line.booked_on - out[-2].booked_on).days <= CATCHUP_PAIR_SPAN_MAX
                and not _is_bridged(out[-2].booked_on, out[-1].booked_on, bridges)
            )
            if is_catchup_twin:
                out.append(line)
                pair_first_by_idx[len(out) - 1] = out[-2].booked_on
                continue
            dropped += 1
            continue
        out.append(line)
    return out if dropped <= OFF_CADENCE_MAX else kept


def _switch(group: Sequence[SpendingLine], kept: Sequence[SpendingLine]) -> SpendingLine | None:
    """The one yearly payment P a monthly series switched to (see the module), else None."""
    last = kept[-1]
    a = -last.amount
    after = [li for li in group if li.booked_on > last.booked_on]
    if any(abs(-li.amount - a) <= a * BAND for li in after):
        return None
    window = SWITCH_GAPS * MONTHLY.max_gap
    yearly = [
        li
        for li in after
        if SWITCH_MIN * a <= -li.amount <= SWITCH_MAX * a
        and (li.booked_on - last.booked_on).days <= window
    ]
    return yearly[0] if len(yearly) == 1 else None


Groups = list[list[list[SpendingLine]]]


def _counted_groups(lines: Iterable[SpendingLine]) -> Groups:
    return series_groups(li for li in lines if counted(li))


def counted_groups(lines: Iterable[SpendingLine]) -> Groups:
    """The joined payee groups (D652) of the lines counted as spending, as `recurring` and
    `payee_group_list` read them; computed once per call and kept by services.recurring."""
    return _counted_groups(lines)


def find(lines: Iterable[SpendingLine], today: date, groups: Groups | None = None) -> list[Found]:
    """Every series in the lines, the left-out ones included (one-off candidates are never
    a series' payment, whatever its state); `groups` the lines' _counted_groups when the caller
    has them."""
    out: list[Found] = []
    for joined_groups in _counted_groups(lines) if groups is None else groups:
        if len(joined_groups) == 1:
            found = _found(joined_groups[0], today)
            if found is not None:
                out.append(found)
            continue
        # D652: the joined group's series, and the own series of each group of payee_groups
        # none of whose lines it holds (another subscription of the merchant)
        joined = _found(
            sorted(
                (li for g in joined_groups for li in g),
                key=lambda li: (li.booked_on, str(li.allocation_id)),
            ),
            today,
        )
        held: set[UUID] = set()
        if joined is not None:
            out.append(joined)
            held = {li.allocation_id for li in joined.lines}
        for group in joined_groups:
            if any(li.allocation_id in held for li in group):
                continue
            found = _found(group, today)
            if found is not None:
                out.append(found)
    return out


def _found(group: Sequence[SpendingLine], today: date) -> Found | None:
    """The series of one payee's lines (oldest first), the first rhythm that holds, else None."""
    for rhythm in RHYTHMS:
        found = _series(group, rhythm)
        if found is None:
            continue
        kept, left_out = found
        paid = _switch(group, kept) if rhythm is MONTHLY else None
        if paid is not None:
            return Found(
                key=_series_key(kept),
                label=_series_label(kept),
                rhythm=YEARLY,
                lines=(*kept, paid),
                missed=(today - paid.booked_on).days // YEARLY.max_gap,
                change=None,
                since=None,
                switched=True,
                left_out=left_out,
            )
        change = _price_change(kept, rhythm)
        if rhythm is MONTHLY and change is None:
            rise = _newest_rise(group, kept)
            if rise is not None:
                kept, change = rise
        return Found(
            key=_series_key(kept),
            label=_series_label(kept),
            rhythm=rhythm,
            lines=tuple(kept),
            missed=(today - kept[-1].booked_on).days // rhythm.max_gap,
            change=None if change is None else change[0],
            since=None if change is None else change[1],
            left_out=left_out,
        )
    return None


Newest = tuple[int, SpendingMarkAnswer, date | None, datetime | None]
Answers = Mapping[tuple[str, RecurringInterval], Newest]


def newest_series_marks(
    marks: Iterable[SeriesMark],
) -> dict[tuple[str, RecurringInterval], Newest]:
    """The newest answer per (key, interval), with its place in the stored order, its day and
    when it was stored."""
    out: dict[tuple[str, RecurringInterval], Newest] = {}
    for i, mark in enumerate(marks):
        out[(mark.key, mark.interval)] = (i, mark.answer, mark.on, mark.at)
    return out


def _newest(found: Found, answers: Answers) -> Newest | None:
    """The answer that counts for a series with its day: per its interval, for a switched
    series the newest across monthly and yearly; on a `mark` series only one stored after its
    „Abo“ (D461)."""
    intervals = (
        (RecurringInterval.MONTHLY, RecurringInterval.YEARLY)
        if found.switched
        else (found.rhythm.interval,)
    )
    given = [answers[(found.key, i)] for i in intervals if (found.key, i) in answers]
    if found.source is SeriesSource.MARK and found.marked_at is not None:
        marked = found.marked_at
        given = [g for g in given if g[3] is not None and g[3] > marked]
    return max(given, key=lambda g: g[0]) if given else None


def _answer(found: Found, answers: Answers) -> SpendingMarkAnswer | None:
    """The answer that counts for a series (_newest's)."""
    newest = _newest(found, answers)
    return None if newest is None else newest[1]


def _still_running(found: Found, answers: Answers) -> bool:
    """§7.29 (b), D392: „Läuft noch“ is the newest answer, given on or after the newest
    payment, and the series has missed no interval since it was given."""
    newest = _newest(found, answers)
    if newest is None or newest[1] is not SpendingMarkAnswer.RUNNING or newest[2] is None:
        return False
    given = newest[2]
    last = found.last.booked_on
    return given >= last and (given - last).days // found.rhythm.max_gap >= found.missed


def reach(
    lines: Iterable[SpendingLine], accounts_through: Mapping[UUID, date] | None = None
) -> dict[UUID, date]:
    """Per account the date its lines reach: the newest of the lines given on it and
    `accounts_through` (the newest line the caller knows of, whatever its kind)."""
    out = dict(accounts_through or {})
    for line in lines:
        if line.account_id not in out or line.booked_on > out[line.account_id]:
            out[line.account_id] = line.booked_on
    return out


def state(found: Found, reached: Mapping[UUID, date]) -> RecurringState:
    """`maybe_ended` when an interval is missed and the account of the newest payment has a
    line after the day it was due at the latest, else `active` (D296 amended)."""
    due = found.last.booked_on + timedelta(days=found.rhythm.max_gap)
    through = reached.get(found.last.account_id)
    if found.missed >= MAYBE_ENDED_AT and through is not None and through > due:
        return RecurringState.MAYBE_ENDED
    return RecurringState.ACTIVE


def _said_yes(
    line: SpendingLine,
    judged: SeriesJudged,
    answers: Answers,
) -> RecurringInterval | None:
    """The interval of a person's „Ja, ein Abo“ on the payment (see the module), else None."""
    if judged.kind is not SpendingJudgementKind.SUBSCRIPTION or judged.interval is None:
        return None
    words = _payee(line.payee, line.purpose).words
    if not words:
        return None
    newest = answers.get((" ".join(words), judged.interval))
    if newest is None or newest[1] not in (SpendingMarkAnswer.SHOWN, SpendingMarkAnswer.RUNNING):
        return None
    return judged.interval


class PayeeAnswers:
    """The payee answers as D458 reads them for many payments: per payee spelling the answers
    whose key is that payee, compared once."""

    def __init__(self, answers: Sequence[PayeeAnswer]) -> None:
        self._answers = [(tuple(a.key.split()), a) for a in answers]
        self._by_words: dict[tuple[str, ...], list[PayeeAnswer]] = {}

    def __bool__(self) -> bool:
        return bool(self._answers)

    def counting(self, line: SpendingLine) -> PayeeAnswer | None:
        """The payee answer that counts for `line` (D458): the newest whose key is its payee and
        whose amount is none or what was paid; None for none or a line naming no payee. An
        „Abo“ (`payee_subscription`) is its payee's by the same key only, never by a shared
        first word; `payee_regular` and `payee_auto` by `same_words` (§7.18)."""
        if not self._answers:
            return None
        words = _payee(line.payee, line.purpose).words
        if not words:
            return None
        given = self._by_words.get(words)
        if given is None:
            given = [
                a
                for k, a in self._answers
                if (
                    k == words
                    if a.answer is SpendingMarkAnswer.PAYEE_SUBSCRIPTION
                    else same_words(k, words)
                )
            ]
            self._by_words[words] = given
        paid = -line.amount
        for answer in reversed(given):
            if answer.amount is None or answer.amount == paid:
                return answer
        return None


def covered(
    lines: Iterable[SpendingLine], answers: Sequence[PayeeAnswer] | PayeeAnswers
) -> dict[UUID, PayeeAnswer]:
    """The counted payments a person's „Abo“ covers (D458: the counting payee answer is
    `payee_subscription`), with that answer."""
    read = answers if isinstance(answers, PayeeAnswers) else PayeeAnswers(answers)
    out: dict[UUID, PayeeAnswer] = {}
    if not read:
        return out
    for line in lines:
        if not counted(line):
            continue
        answer = read.counting(line)
        if answer is not None and answer.answer is SpendingMarkAnswer.PAYEE_SUBSCRIPTION:
            out[line.allocation_id] = answer
    return out


MARK_MONTHLY_GAP = 45  # D460: the median gap in days up to which a marked payee is monthly
MARK_QUARTERLY_GAP = 135  # and up to which quarterly; above it yearly


def _mark_rhythm(lines: Sequence[SpendingLine], judged: Mapping[UUID, SeriesJudged]) -> Rhythm:
    """D460: the interval of a `mark` series (see the module); `lines` oldest first."""
    for line in reversed(lines):
        j = judged.get(line.allocation_id)
        if j is not None and j.kind is SpendingJudgementKind.SUBSCRIPTION and j.interval:
            return RHYTHM_OF[j.interval]
    if len(lines) < 2:
        return MONTHLY
    gap = median((b.booked_on - a.booked_on).days for a, b in zip(lines, lines[1:], strict=False))
    if gap <= MARK_MONTHLY_GAP:
        return MONTHLY
    return QUARTERLY if gap <= MARK_QUARTERLY_GAP else YEARLY


def _mark_found(
    lines: Sequence[SpendingLine], judged: Mapping[UUID, SeriesJudged], at: datetime | None
) -> Found:
    return Found(
        key=_key(lines),
        label=_label(lines[-1]),
        rhythm=_mark_rhythm(lines, judged),
        lines=tuple(lines),
        missed=0,  # set once its payments are joined (ai_found)
        change=None,
        since=None,
        source=SeriesSource.MARK,
        marked_at=at,
    )


def _newest_at(answers: Iterable[PayeeAnswer]) -> datetime | None:
    stamps = [a.at for a in answers if a.at is not None]
    return max(stamps) if stamps else None


def ai_found(
    lines: Iterable[SpendingLine],
    judged: Mapping[UUID, SeriesJudged],
    found: Sequence[Found],
    today: date,
    answers: Answers | None = None,
    payees: Sequence[PayeeAnswer] = (),
    groups: Groups | None = None,
) -> list[Found]:
    """The AI's series and the `mark` series of a person's „Abo“ (see the module), every state,
    before their answers; `answers` (newest_series_marks) only for „Ja, ein Abo“, `payees` the
    payee answers in the order stored. No `mark` series for a group the code holds (held_by
    still holds its covered payments)."""
    lines = list(lines)
    held = {li.allocation_id for f in found for li in f.lines}
    # D653: a code series' payment off its cadence (a prorated upgrade charge) is no AI series'
    left_out = {i for f in found for i in f.left_out}
    code_keys = {(f.key, f.rhythm.interval) for f in found}
    code_keys |= {(f.key, RecurringInterval.MONTHLY) for f in found if f.switched}
    marked = covered(lines, payees)
    out: list[Found] = []
    # D652: one payee as the code's series read it, so a person's „Abo“ on the changed text of a
    # payee whose code series stands makes no second series
    for joined in _counted_groups(lines) if groups is None else groups:
        group = (
            joined[0]
            if len(joined) == 1
            else sorted(
                (li for g in joined for li in g),
                key=lambda li: (li.booked_on, str(li.allocation_id)),
            )
        )
        mark: Found | None = None
        mine = [li for li in group if li.allocation_id in marked]
        if mine and not any(li.allocation_id in held for li in group):
            mark = _mark_found(mine, judged, _newest_at(marked[li.allocation_id] for li in mine))
        by_interval: dict[RecurringInterval, list[SpendingLine]] = {}
        for line in group:
            if line.allocation_id in marked:
                continue  # the person's „Abo“ decides it, never the AI's (D459)
            j = judged.get(line.allocation_id)
            if j is None:
                continue
            said_yes = _said_yes(line, j, answers or {})
            if said_yes is not None:
                by_interval.setdefault(said_yes, []).append(line)
                continue
            if (
                j.kind is not SpendingJudgementKind.SUBSCRIPTION
                or j.interval is None
                or not j.counts()
            ):
                continue
            by_interval.setdefault(j.interval, []).append(line)
        for interval, held_lines in by_interval.items():
            if any(li.allocation_id in held or li.allocation_id in left_out for li in held_lines):
                continue
            key = _key(held_lines)
            if (key, interval) in code_keys:
                continue
            if mark is not None and (key, interval) == (mark.key, mark.rhythm.interval):
                joined = sorted(
                    (*mark.lines, *held_lines), key=lambda li: (li.booked_on, str(li.allocation_id))
                )
                mark = replace(mark, lines=tuple(joined), label=_label(joined[-1]))
                continue
            rhythm = RHYTHM_OF[interval]
            last = held_lines[-1]
            out.append(
                Found(
                    key=key,
                    label=_label(_cadence_newest(held_lines) if rhythm is MONTHLY else last),
                    rhythm=rhythm,
                    lines=tuple(held_lines),
                    missed=(today - last.booked_on).days // rhythm.max_gap,
                    change=None,
                    since=None,
                    source=SeriesSource.AI,
                    reason=judged[last.allocation_id].reason,
                )
            )
        if mark is not None:
            days = (today - mark.last.booked_on).days
            out.append(replace(mark, missed=days // mark.rhythm.max_gap))
    return out


def ai_monthly(amount: Decimal, interval: RecurringInterval) -> Decimal:
    """An AI series' expected monthly amount: its newest payment ÷ 1, 3 or 12, to the cent
    half-up (D335)."""
    per = {RecurringInterval.MONTHLY: 1, RecurringInterval.QUARTERLY: 3}.get(interval, 12)
    return (amount / per).quantize(Decimal("0.01"), ROUND_HALF_UP)


def held_by(
    lines: Iterable[SpendingLine],
    marks: Iterable[SeriesMark],
    judged: Mapping[UUID, SeriesJudged],
    today: date,
    payees: Sequence[PayeeAnswer] = (),
) -> dict[UUID, SeriesSource]:
    """The payments a series holds (rules/health/one_offs step 3) and who found it: every
    series the code finds, whatever its state or answer; every AI series not answered „kein
    Abo“; every payment a person's „Abo“ covers (§7.35 (a)) unless its `mark` series was
    answered „Kein Abo“ or „Abo beendet“ after it (D461); `mark` before `ai` before `code`."""
    lines = list(lines)
    groups = _counted_groups(lines)
    found = find(lines, today, groups)
    answers = newest_series_marks(marks)
    out = {li.allocation_id: SeriesSource.CODE for f in found for li in f.lines}
    hidden: set[UUID] = set()
    for f in ai_found(lines, judged, found, today, answers, payees, groups):
        ids = {li.allocation_id for li in f.lines}
        if _answer(f, answers) in HIDING_ANSWERS:
            if f.source is SeriesSource.MARK:
                hidden |= ids
            continue
        if f.source is SeriesSource.AI:
            out.update(dict.fromkeys(ids, SeriesSource.AI))
        elif f.source is SeriesSource.MARK:
            out.update(dict.fromkeys(ids, SeriesSource.MARK))  # an AI series joined to it too
    for i in covered(lines, payees):
        if i not in hidden:
            out[i] = SeriesSource.MARK
    return out


def series_held(
    lines: Iterable[SpendingLine],
    marks: Iterable[SeriesMark],
    judged: Mapping[UUID, SeriesJudged],
    today: date,
    payees: Sequence[PayeeAnswer] = (),
) -> frozenset[UUID]:
    """The payments a series holds (held_by's)."""
    return frozenset(held_by(lines, marks, judged, today, payees))


def _cadence_newest(lines: Sequence[SpendingLine]) -> SpendingLine:
    """D653 amended 12 Dec 2026: a monthly AI series' newest payment on the cadence: walking
    its payments oldest first, one dated less than the monthly lower gap after the previous one
    kept is skipped (a prorated upgrade charge 4 days after the regular one)."""
    kept = lines[0]
    for line in lines[1:]:
        if (line.booked_on - kept.booked_on).days >= MONTHLY.min_gap:
            kept = line
    return kept


def _amount_line(found: Found, one_offs: AbstractSet[UUID]) -> SpendingLine:
    """The payment a series' amount is read from: its newest; for a `mark` series the newest
    the person has not marked „Einmalig“ (D459 amended after the review of 8 Dec 2026), the
    newest when every one is; for a monthly AI series its newest on the cadence (D653
    amended)."""
    if found.source is SeriesSource.MARK:
        for line in reversed(found.lines):
            if line.allocation_id not in one_offs:
                return line
    if found.source is SeriesSource.AI and found.rhythm is MONTHLY:
        return _cadence_newest(found.lines)
    return found.last


def _shown(
    found: Found,
    reached: Mapping[UUID, date],
    *,
    with_lines: bool,
    one_offs: AbstractSet[UUID] = frozenset(),
) -> RecurringSeries:
    last = -_amount_line(found, one_offs).amount
    return RecurringSeries(
        key=found.key,
        label=found.label,
        interval=found.rhythm.interval,
        state=state(found, reached),
        last_amount=last,
        last_on=found.last.booked_on,
        yearly_total=last * found.rhythm.per_year,
        change=found.change,
        since=found.since,
        # phase 10 §7.27 (c), D380: the amount before the change (the payment before its run)
        before=None if found.change is None else last - found.change,
        payments=len(found.lines),
        sources=[li.allocation_id for li in found.lines],
        lines=[li.payment() for li in found.lines] if with_lines else [],
        source=found.source,
        reason=found.reason,
    )


def _order(series: RecurringSeries) -> tuple[object, ...]:
    return (series.change is None, -series.yearly_total, series.key, series.interval.value)


def recurring(
    lines: Iterable[SpendingLine],
    marks: Iterable[SeriesMark] = (),
    *,
    today: date,
    history_start: date | None,
    with_lines: bool = True,
    accounts_through: Mapping[UUID, date] | None = None,
    judged: Mapping[UUID, SeriesJudged] | None = None,
    payees: Sequence[PayeeAnswer] = (),
    one_offs: AbstractSet[UUID] = frozenset(),
    groups: "Groups | None" = None,
) -> RecurringPayments:
    """§7.9 (b): the series shown and hidden as of `today` (see the module).
    `accounts_through`: per account the newest line the caller knows of (any line imported on
    it), which the state reads beside the lines given. `judged`: each payment's newest
    judgement (phase 10 D335), the AI's series listed beside the code's; `payees` the payee
    answers in the order stored, a person's „Abo“ listed as a `mark` series (§7.35 (a));
    `one_offs` the payments the person marked „Einmalig“, which never set a `mark` series'
    amount (D459). `groups`: the lines' counted_groups when the caller has them (phase 10
    D660: the payee names read the same groups)."""
    lines = list(lines)
    reached = reach(lines, accounts_through)
    answers = newest_series_marks(marks)
    shown: list[RecurringSeries] = []
    hidden: list[RecurringSeries] = []
    if groups is None:
        groups = _counted_groups(lines)
    code = find(lines, today, groups)
    for found in [*code, *ai_found(lines, judged or {}, code, today, answers, payees, groups)]:
        if not found.listed:
            continue
        row = _shown(found, reached, with_lines=with_lines, one_offs=one_offs)
        answer = _answer(found, answers)
        if answer is SpendingMarkAnswer.NOT_SUBSCRIPTION:
            row = row.model_copy(update={"not_subscription": True})
        elif row.state is RecurringState.MAYBE_ENDED and _still_running(found, answers):
            row = row.model_copy(update={"state": RecurringState.ACTIVE})
        (hidden if answer in HIDING_ANSWERS else shown).append(row)
    shown.sort(key=_order)
    hidden.sort(key=_order)
    active = [s for s in shown if s.state is RecurringState.ACTIVE]
    return RecurringPayments(
        as_of=today,
        history_start=history_start,
        yearly_detectable=(
            history_start is not None and (today - history_start).days >= YEARLY_HISTORY_DAYS
        ),
        count=len(active),
        yearly_total=sum((s.yearly_total for s in active), ZERO),
        series=shown,
        hidden=hidden,
    )
