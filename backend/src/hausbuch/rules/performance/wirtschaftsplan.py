"""A Wirtschaftsplan's passable monthly part, as the Nebenkostenpauschale check reads it
(docs/phases/phase-4.md D155 (g1), (g3); fixture tests/fixtures/phase4/wirtschaftsplan_passable
.yaml). Pure, Decimal.

The model reads the plan's cost lines with the mark the plan itself prints (principle 1: AI
extracts); code turns them into monthly amounts, checks them against the advance and sums the
passable ones. A figure that goes into a letter to the tenants is never guessed: when nothing
gives it, the part is unknown, and the check asks the household for it (D155 (g4)).

The advance is the plan's total − its Rücklage. Candidates, the first accepted wins:
1. a value the household typed (`passable_hand`), when not above the advance;
2. the cost lines: every line `Kostenart | amount | period | mark` with a plain amount, a month
   or year period and a mark umlagefaehig, nicht_umlagefaehig or ruecklage; at least one
   passable line; the total known; the lines other than the Rücklage within less than 1.00 €
   a month of the advance (the Rücklage: the reading's, else the Rücklage lines'). The part is
   Σ of the passable lines' monthly amounts (a yearly one ÷ 12, unrounded), half-up to the
   cent;
3. the printed „davon umlagefähig“ (`passable_printed`), when not above the advance.

A part from the cost lines or the printed figure that equals the advance to the cent is
refused (amended after the review, 5 Dec 2026): a WEG plan's advance always holds
non-passable administration, so a part equal to it means the plan did not split it. A
typed value equal to the advance is the household's and is taken.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from hausbuch.rules.extraction_parse import normalize_value
from hausbuch.rules.tax.rounding import cents
from hausbuch.schemas.ai import ExtractedValue
from hausbuch.schemas.performance import PassableFrom, PlanPassable, WirtschaftsplanFact

ZERO = Decimal("0.00")
# The lines other than the Rücklage must come within less than this of the advance a month:
# a plan rounds its advance to whole euros.
BALANCE_BELOW = Decimal("1.00")

PASSABLE = "umlagefaehig"
NOT_PASSABLE = "nicht_umlagefaehig"
RUECKLAGE = "ruecklage"
_MARKS = frozenset({PASSABLE, NOT_PASSABLE, RUECKLAGE})
_MONTH = frozenset({"monat", "monatlich", "mtl", "mon", "pro_monat"})
_YEAR = frozenset({"jahr", "jaehrlich", "jahrlich", "pro_jahr", "p_a"})
# An amount as printed: a number with its separators, a sign, a currency and nothing else
# („ca. 90“ is not an amount).
_PLAIN_AMOUNT = re.compile(r"[-−+]?\s*[\d][\d.,\s]*\s*(€|eur|euro)?\s*-?")
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})


@dataclass(frozen=True)
class PlanCostLine:
    """One cost line of a plan as read: its Kostenart, its monthly amount (unrounded) and the
    mark the plan prints (umlagefaehig, nicht_umlagefaehig, ruecklage)."""

    text: str
    monthly: Decimal
    mark: str


def _code(text: str) -> str:
    """A mark or period as a code: casefolded, umlauts written out, spaces and dashes as _."""
    folded = text.casefold().translate(_UMLAUTS).strip().strip(".")
    return re.sub(r"[\s\-]+", "_", folded)


def _amount(raw: str) -> Decimal | None:
    if not _PLAIN_AMOUNT.fullmatch(raw.casefold().strip()):
        return None
    try:
        return Decimal(normalize_value(raw, "money"))
    except (ValueError, InvalidOperation):
        return None


def plan_cost_lines(items: Sequence[str]) -> list[PlanCostLine] | None:
    """The stored cost lines as PlanCostLines; None when there are none, or when any line does
    not have the four parts, a plain amount, a month or year period and one of the three marks
    (`unbekannt` included: the plan marks that line neither way)."""
    if not items:
        return None
    out = []
    for item in items:
        parts = [" ".join(part.split()) for part in item.split("|")]
        if len(parts) != 4 or not parts[0]:
            return None
        text, raw_amount, period, raw_mark = parts
        amount = _amount(raw_amount)
        mark = _code(raw_mark)
        unit = _code(period)
        if amount is None or mark not in _MARKS:
            return None
        if unit in _MONTH:
            monthly = amount
        elif unit in _YEAR:
            monthly = amount / 12
        else:
            return None
        out.append(PlanCostLine(text=text, monthly=monthly, mark=mark))
    return out


def _from_lines(plan: WirtschaftsplanFact) -> Decimal | None:
    lines = plan_cost_lines(plan.cost_lines)
    if lines is None or plan.total_monthly is None:
        return None
    passable = [line.monthly for line in lines if line.mark == PASSABLE]
    if not passable:
        return None
    ruecklage = plan.ruecklage_monthly
    if ruecklage is None:
        ruecklage = sum((line.monthly for line in lines if line.mark == RUECKLAGE), ZERO)
    advance = plan.total_monthly - ruecklage
    others = sum((line.monthly for line in lines if line.mark != RUECKLAGE), ZERO)
    if abs(others - advance) >= BALANCE_BELOW:
        return None
    part = cents(sum(passable, ZERO))
    # the whole advance is never a split: the plan did not mark its passable part
    return part if ZERO <= part < advance else None


def plan_passable(plan: WirtschaftsplanFact) -> PlanPassable:
    """D155 (g1), (g3): the plan's passable monthly part and where it came from; unknown (both
    None) when nothing gives it."""
    cap = None
    if plan.total_monthly is not None:
        cap = plan.total_monthly - (plan.ruecklage_monthly or ZERO)

    def within(value: Decimal | None) -> bool:
        return value is not None and (cap is None or value <= cap)

    def split(value: Decimal | None) -> bool:
        """Within the advance and not the whole of it (a read part, never a typed one)."""
        return within(value) and value != cap

    if within(plan.passable_hand):
        return PlanPassable(monthly=plan.passable_hand, source=PassableFrom.HAND)
    lines = _from_lines(plan)
    if lines is not None:
        return PlanPassable(monthly=lines, source=PassableFrom.COST_LINES)
    if split(plan.passable_printed):
        return PlanPassable(monthly=plan.passable_printed, source=PassableFrom.PRINTED)
    return PlanPassable()


# --- Reading a stored field (the service's side of D155 (g1)) ------------------------------

_NAMES_PASSABLE = re.compile(r"umlagefaehig|umlegbar")
# „nicht“ anywhere before the word on its line (other words between included), or „n.“
_NOT_BEFORE = re.compile(r"\bnicht\b|(?:^|[\s(])n\.")
# An amount as a line prints it: „1.234,56“, „190,00“, „190.00“, „190“
_LINE_AMOUNT = re.compile(r"\d{1,3}(?:[.\s]\d{3})+(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?")


def _money(value: object) -> Decimal | None:
    if value is None:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount < 0:
        return None
    return cents(amount)


def typed_passable(value: ExtractedValue) -> Decimal | None:
    """A passable part the household typed into the plan's reading: a value with no citation
    that validates with high confidence (a hand-written field, D37); None otherwise. A value
    the model read always carries its citation."""
    if value.value is None or "cited" in value.checks or "validates" not in value.checks:
        return None
    return _money(value.value) if value.confidence == "high" else None


def _amounts(line: str) -> set[Decimal]:
    out = set()
    for token in _LINE_AMOUNT.findall(line):
        try:
            out.add(cents(Decimal(normalize_value(token, "money"))))
        except (ValueError, InvalidOperation):
            continue
    return out


def _names_passable(line: str) -> bool:
    """The line names „umlagefähig“ or „umlegbar“ with no „nicht“ (or „n.“) before it."""
    return any(
        not _NOT_BEFORE.search(line[: match.start()]) for match in _NAMES_PASSABLE.finditer(line)
    )


def printed_passable(value: ExtractedValue) -> Decimal | None:
    """The plan's printed „davon umlagefähig“ as read: only cited with high confidence (the
    value is in the quote) and only when the value's own line names the passable part. The
    API cites a whole page, so the quote is split at its line breaks: one line must hold the
    value's amount and name „umlagefähig“ or „umlegbar“ with no „nicht“ before that word,
    never the whole advance's line („Vorschuss auf Bewirtschaftung“) or the part not
    passable (amended after the review, 5 Dec 2026)."""
    if value.value is None or value.confidence != "high" or value.source is None:
        return None
    amount = _money(value.value)
    if amount is None:
        return None
    quote = value.source.quote.casefold().translate(_UMLAUTS)
    for line in quote.splitlines():
        if amount in _amounts(line) and _names_passable(line):
            return amount
    return None
