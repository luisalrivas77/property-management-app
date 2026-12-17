"""Phase 11 step 3 (docs/phases/phase-11.md §6.2, §7, D676, D677, D684): the model flag's gate
against tests/fixtures/phase11/deduction_flag_gate.yaml (the contract), and the parts of the
gate the fixture does not reach: the answer's parser, the quote check, a split transaction,
the rebuild of a stored flag and the request. Invented payees only."""

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fixture_models_phase11 import TAX_YEAR, FlagCase, ident, load

from hausbuch.ai.requests import flag_request, flag_schema
from hausbuch.evals.reading import eval_settings
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.deductions.flag import (
    DueLine,
    batches,
    due,
    flag_data,
    flag_key,
    flag_kinds,
    keep_flags,
    model_found,
    quoted,
    read_flags,
    request_line,
)
from hausbuch.rules.tax.deductions.matchers import find
from hausbuch.schemas.ai import AiJob
from hausbuch.schemas.allocation import AllocationCategory as C
from hausbuch.schemas.deductions import DeductionCandidate, FinderLine, FlagRequestLine
from hausbuch.schemas.enums import AccountPurpose

GATE = load("deduction_flag_gate")
CATALOGUE = registry.deductions(TAX_YEAR)


def _texts(line: DueLine) -> dict[str, str | None]:
    return {
        "counterparty_name": line.first.payee,
        "purpose": line.first.purpose,
        "booking_text": line.first.booking_text,
    }


def _stored(line: DueLine, kind: str, reason: dict) -> DeductionCandidate:
    return DeductionCandidate(
        id=uuid4(),
        workspace_id=ident("workspace"),
        candidate_key=flag_key(TAX_YEAR, kind, line.transaction_id),
        tax_year=TAX_YEAR,
        deduction_key=kind,
        transaction_id=line.transaction_id,
        allocation_id=line.first.allocation_id,
        found_by="model",
        catalogue_version=CATALOGUE.version,
        reason=reason,
        status="open",
        recorded_at=datetime(2026, 12, 14, 9, tzinfo=UTC),
    )


@pytest.mark.parametrize("case", [pytest.param(c, id=c.name) for c in GATE.cases])
def test_gate(case: FlagCase):
    lines = case.world.finder_lines()
    found = find(TAX_YEAR, CATALOGUE, lines)
    scanned = {ident(f"tx:{label}") for label in case.scanned}
    waiting = due(TAX_YEAR, CATALOGUE, lines, found, frozenset(), scanned)
    # The consent switch (D677): off, nothing is sent and every line waiting is held back.
    sent_lines = waiting if case.consent else []
    held_back = 0 if case.consent else len(waiting)
    assert [d.first.allocation_id for d in sent_lines] == [ident(x) for x in case.expect_sent]
    assert held_back == case.expect_held_back
    sent = [request_line(i, d, _texts(d)) for i, d in enumerate(sent_lines, start=1)]
    if case.expect_fields is not None:
        for line in flag_data(CATALOGUE, sent)["lines"]:
            assert set(line) == set(case.expect_fields)
    if not case.answers:
        assert case.expect_stored == []
        return
    kept = keep_flags(read_flags(json.dumps({"flags": case.answers})), sent, CATALOGUE)
    assert len(kept) == len(case.expect_stored)
    for flag, want in zip(kept, case.expect_stored, strict=True):
        line = sent_lines[flag.line - 1]
        assert line.first.allocation_id == ident(want["line"])
        assert flag.kind == want["kind"]
        assert flag.reason == want["reason"]  # no amount, share or form line survives
        # Stored and read again, it is a candidate found by the model, of the line's amount.
        (rebuilt,) = model_found(
            TAX_YEAR, CATALOGUE, lines, found, {uuid4(): _stored(line, flag.kind, flag.reason)}
        )
        assert rebuilt.found_by == want["found_by"]
        assert rebuilt.paid == -line.amount
        assert rebuilt.reason == want["reason"]


# --- The parts the fixture does not reach -------------------------------------------------


def _line(label: str, amount: str, *, tx: str | None = None, **kw) -> FinderLine:
    fields = {
        "allocation_id": ident(label),
        "transaction_id": ident(f"tx:{tx or label}"),
        "account_purpose": AccountPurpose.PRIVATE,
        "owner_ids": [ident("A")],
        "booking_date": date(2026, 3, 2),
        "amount": Decimal(amount),
        "category": "hh_online_shopping",
        "payee": "Versandhaus Beispiel",
        "purpose": "Bestellung 4711 Fachbuch Steuerrecht",
        "booking_text": "Lastschrift",
    }
    return FinderLine.model_validate(fields | kw)


def _sent(*texts) -> list[FlagRequestLine]:
    return [
        FlagRequestLine(
            line=i,
            counterparty_name=t,
            purpose="Bestellung 4711 Fachbuch  Steuerrecht",
            booking_text="Lastschrift",
            amount=Decimal("-34.90"),
            booking_date=date(2026, 3, 2),
            account_kind="bank_current",
            category="hh_online_shopping",
        )
        for i, t in enumerate(texts, start=1)
    ]


def test_a_split_transaction_is_sent_once_with_its_sum():
    lines = [
        _line("a1", "-20.00", tx="t"),
        _line("a2", "-14.90", tx="t", category="hh_other"),
        _line("b", "-12.00"),
    ]
    waiting = {d.transaction_id: d for d in due(TAX_YEAR, CATALOGUE, lines, [], frozenset(), set())}
    assert set(waiting) == {ident("tx:t"), ident("tx:b")}
    split = waiting[ident("tx:t")]
    line = request_line(1, split, _texts(split))
    assert line.amount == Decimal("-34.90")
    assert line.category == "hh_online_shopping"  # the largest part's code
    # scanned: the transaction, so neither part goes again
    left = due(TAX_YEAR, CATALOGUE, lines, [], frozenset(), {ident("tx:t")})
    assert [d.transaction_id for d in left] == [ident("tx:b")]


def test_a_decided_or_code_found_line_is_never_due():
    lines = [_line("a", "-34.90"), _line("b", "-1299.00", category="hh_electronics")]
    found = find(TAX_YEAR, CATALOGUE, lines)
    assert [f.allocation_ids for f in found] == [[ident("b")]]  # code finds the laptop
    assert due(TAX_YEAR, CATALOGUE, lines, found, frozenset(), set())[0].lines == (lines[0],)
    assert due(TAX_YEAR, CATALOGUE, lines, found, frozenset({ident("tx:a")}), set()) == []


@pytest.mark.parametrize(
    ("answer", "kept"),
    [
        ({"confidence": 0.9}, "0.9"),  # a JSON number is taken
        ({"confidence": 1}, "0.999999"),  # Rate holds less than 1
        ({"confidence": "0.6"}, "0.6"),  # the floor itself is kept
        ({"confidence": "0.59"}, None),
        ({"kind": "none"}, None),
        ({"kind": None}, None),
        ({"kind": "telecom"}, None),  # a catalogue kind, but not one the model may name
        ({"line": 2}, None),  # no such line
        ({"reason_de": "  "}, None),
        ({"cited_text": ""}, None),
        ({"cited_text": "fachbuch   steuerrecht"}, "0.9"),  # case and spaces folded
        ({"cited_text": "Fachbuch Steuerrecht 2026"}, None),  # a word the line lacks
        ({"cited_text": "34,90"}, None),  # the amount is no text of the line
        ({"cited_text": "Fac"}, None),  # under QUOTE_MIN characters (step 3 review)
        ({"cited_text": "Fach"}, "0.9"),
    ],
)
def test_what_code_keeps_of_an_answer(answer, kept):
    base = {
        "line": 1,
        "kind": "work_equipment",
        "cited_text": "Fachbuch",
        "reason_de": "Ein Fachbuch.",
        "confidence": "0.9",
    }
    got = keep_flags(read_flags(json.dumps({"flags": [base | answer]})), _sent("V"), CATALOGUE)
    if kept is None:
        assert got == []
    else:
        assert [g.reason["confidence"] for g in got] == [kept]


def test_one_flag_per_line_and_unparsable_answers():
    two = [
        {"line": 1, "kind": "work_equipment", "cited_text": "Fachbuch", "reason_de": "A.",
         "confidence": "0.9"},
        {"line": 1, "kind": "training", "cited_text": "Fachbuch", "reason_de": "B.",
         "confidence": "0.95"},
    ]  # fmt: skip
    kept = keep_flags(read_flags(json.dumps({"flags": two})), _sent("V"), CATALOGUE)
    assert [(k.kind, k.reason["text"]) for k in kept] == [("work_equipment", "A.")]
    # Malformed, the whole answer (step 3 review, D684 amended: the job counts an attempt):
    # not the object, fenced, no list, or an entry that is not an object or not valid.
    entry = two[0]
    malformed = [
        "", "[]", "null", '{"answers": []}', '{"flags": {}}', '{"flags": null}',
        '```json\n{"flags": []}\n```',
        json.dumps({"flags": [entry, "not an object"]}),
        json.dumps({"flags": [None]}),
        json.dumps({"flags": [entry | {"confidence": "hoch"}]}),
        json.dumps({"flags": [entry | {"confidence": -0.5}]}),
        json.dumps({"flags": [entry | {"line": 0}]}),
    ]  # fmt: skip
    for text in malformed:
        with pytest.raises(ValueError):
            read_flags(text)
    assert read_flags('{"flags": []}') == []


def test_a_figure_in_the_reason_keeps_the_flag_without_its_text():
    """F5 (step 3 review): the reviewer's reason with an amount, a share and a form line."""
    line = FlagRequestLine(
        line=1,
        counterparty_name="Elektronik Muster",
        purpose="Bestellung 77 Notebook",
        booking_text="Kartenzahlung",
        amount=Decimal("-89.00"),
        booking_date=date(2026, 3, 3),
        account_kind="bank_current",
        category="hh_other",
    )
    base = {"line": 1, "kind": "work_equipment", "cited_text": "Notebook", "confidence": 0.9}
    for reason in (
        "Notebook 1.299,00 EUR, davon 20 % = 259,80 EUR absetzbar (Anlage N Zeile 42).",
        "Ein Notebook für 89 €.",
        "Zu 100 % beruflich.",
        "Kostet 89,00.",
    ):
        answer = json.dumps({"flags": [base | {"reason_de": reason}]})
        (kept,) = keep_flags(read_flags(answer), [line], CATALOGUE)
        assert kept.reason == {"cited_text": "Notebook", "confidence": "0.9"}, reason
    # a paragraph sign or a plain number is no figure
    for reason in ("Kann nach §35a zählen.", "Bestellung 77: ein Notebook für die Arbeit."):
        answer = json.dumps({"flags": [base | {"reason_de": reason}]})
        (kept,) = keep_flags(read_flags(answer), [line], CATALOGUE)
        assert kept.reason["text"] == reason


def test_the_quote_is_checked_per_field():
    (line,) = _sent("Muster GmbH")
    assert quoted("Muster", line) and quoted("Lastschrift", line)
    # folding drops whitespace, so a quote across two fields must not pass
    assert not quoted("GmbH Bestellung", line)


def test_a_stored_flag_is_rebuilt_only_while_its_line_is_the_models():
    line = _line("a", "-34.90")
    (waiting,) = due(TAX_YEAR, CATALOGUE, [line], [], frozenset(), set())
    row = _stored(waiting, "work_equipment", {"text": "A.", "cited_text": "Fachbuch"})
    stored = {row.candidate_key: row}
    (found,) = model_found(TAX_YEAR, CATALOGUE, [line], [], stored)
    assert (found.key, found.found_by, found.paid) == (row.candidate_key, "model", Decimal("34.90"))
    assert found.owner_id == ident("A") and found.value["gross"] == "34.90"
    # re-booked into a code a matcher reads: code's candidate, the model's is not rebuilt
    rebooked = line.model_copy(update={"amount": Decimal("-1299.00"), "category": C.HH_ELECTRONICS})
    code = find(TAX_YEAR, CATALOGUE, [rebooked])
    assert model_found(TAX_YEAR, CATALOGUE, [rebooked], code, stored) == []
    # re-booked into a code the finder skips (groceries, a never code): none
    skipped = line.model_copy(update={"category": C.HH_GROCERIES})
    assert model_found(TAX_YEAR, CATALOGUE, [skipped], [], stored) == []
    # a kind the model may no longer name
    other = row.model_copy(update={"deduction_key": "telecom"})
    assert model_found(TAX_YEAR, CATALOGUE, [line], [], {other.candidate_key: other}) == []


def test_the_request_is_the_classify_tier_with_the_closed_list_of_kinds():
    settings = eval_settings()
    data = flag_data(CATALOGUE, _sent("Versandhaus Beispiel"))
    request = flag_request(settings, data)
    assert (request.job, request.tier, request.model) == (
        AiJob.FLAG,
        "classify",
        settings.ai_model_classify,
    )
    kinds = [k.key for k in flag_kinds(CATALOGUE)]
    assert [k["key"] for k in data["kinds"]] == kinds
    assert "telecom" not in kinds and "work_equipment" in kinds
    entry = flag_schema(tuple(kinds))["properties"]["flags"]["items"]
    assert entry["properties"]["kind"]["enum"] == kinds
    assert "amount" not in entry["properties"]  # the model is never asked for a figure
    assert request.sha256() == flag_request(settings, data).sha256()


def test_a_line_with_a_failed_attempt_goes_alone():
    """D684 amended (step 3 review): a line with a failed attempt is sent alone, first; the
    others batch as before, in order."""
    lines = [DueLine(ident(f"tx:{i}"), (_line(str(i), "-20.00", tx=str(i)),)) for i in range(5)]
    retried = {ident("tx:1"), ident("tx:3")}
    got = [[d.transaction_id for d in b] for b in batches(lines, retried, size=2)]
    assert got == [
        [ident("tx:1")],
        [ident("tx:3")],
        [ident("tx:0"), ident("tx:2")],
        [ident("tx:4")],
    ]
    assert [len(b) for b in batches(lines, set(), size=2)] == [2, 2, 1]


def test_model_found_groups_recurring_companies_and_preserves_decided_and_retail():
    """Open model-flagged lines for non-retail companies group by (kind, payee_key, owner),
    while retail categories, nameless payees, and already-decided tx: lines stay per-line."""
    lines = [
        _line(
            "h1", "-49.00", category=C.HH_OTHER, payee="Helius RPC", booking_date=date(2026, 1, 10)
        ),
        _line(
            "h2", "-49.00", category=C.HH_OTHER, payee="Helius RPC", booking_date=date(2026, 2, 10)
        ),
        _line(
            "h3", "-49.00", category=C.HH_OTHER, payee="Helius RPC", booking_date=date(2026, 3, 10)
        ),
        # Retail category stays per-transaction even for the same payee
        _line("a1", "-34.90", category=C.HH_ONLINE_SHOPPING, payee="Amazon EU"),
        _line("a2", "-44.90", category=C.HH_ONLINE_SHOPPING, payee="Amazon EU"),
        # Nameless payee stays per-transaction
        _line("n1", "-19.00", category=C.HH_OTHER, payee=None, purpose="Software Abo"),
        # One individually decided line + one open line for Vultr
        _line(
            "v1", "-12.00", category=C.HH_OTHER, payee="Custom Host", booking_date=date(2026, 1, 5)
        ),
        _line(
            "v2", "-12.00", category=C.HH_OTHER, payee="Custom Host", booking_date=date(2026, 2, 5)
        ),
    ]
    reason = {"text": "Beruflich.", "cited_text": "Fachbuch", "confidence": "0.9"}
    stored = {}
    for line in lines:
        dline = DueLine(line.transaction_id, (line,))
        row = _stored(dline, "work_equipment", reason)
        if line.allocation_id == ident("v1"):
            row = row.model_copy(update={"status": "dismissed", "dismiss_reason": "private"})
        stored[row.candidate_key] = row

    decided = frozenset({ident("tx:v1")})
    out = model_found(TAX_YEAR, CATALOGUE, lines, [], stored, decided)
    summary = [(f.payee, f.paid, f.group_key is not None, len(f.transaction_ids)) for f in out]
    assert summary == [
        ("Custom Host", Decimal("12.00"), False, 1),  # v1 individually decided
        ("Helius RPC", Decimal("147.00"), True, 3),  # h1+h2+h3 grouped
        ("Custom Host", Decimal("12.00"), True, 1),  # v2 grouped without double-counting v1
        ("Amazon EU", Decimal("34.90"), False, 1),
        ("Amazon EU", Decimal("44.90"), False, 1),
        (None, Decimal("19.00"), False, 1),
    ]


def test_model_found_keeps_household_services_per_transaction():
    """Household services (section 35a) need an explicit labour_cost per invoice, so a second
    model-flagged payment to the same tradesman stays an open tx: card."""
    lines = [
        _line(
            "hw1",
            "-350.00",
            category=C.HH_OTHER,
            payee="Maler Muster GmbH",
            booking_date=date(2026, 1, 15),
        ),
        _line(
            "hw2",
            "-350.00",
            category=C.HH_OTHER,
            payee="Maler Muster GmbH",
            booking_date=date(2026, 2, 15),
        ),
    ]
    reason = {"text": "Handwerker", "cited_text": "Maler", "confidence": "0.9"}
    row1 = _stored(DueLine(lines[0].transaction_id, (lines[0],)), "services_handwerker", reason)
    row1 = row1.model_copy(update={"status": "confirmed", "return_input_id": ident("ri-hw1")})
    row2 = _stored(DueLine(lines[1].transaction_id, (lines[1],)), "services_handwerker", reason)
    stored = {row1.candidate_key: row1, row2.candidate_key: row2}

    out = model_found(
        TAX_YEAR,
        CATALOGUE,
        lines,
        [],
        stored,
        frozenset({lines[0].transaction_id}),
    )
    assert [(f.key, f.group_key, f.transaction_id, f.paid) for f in out] == [
        (row1.candidate_key, None, lines[0].transaction_id, Decimal("350.00")),
        (row2.candidate_key, None, lines[1].transaction_id, Decimal("350.00")),
    ]
