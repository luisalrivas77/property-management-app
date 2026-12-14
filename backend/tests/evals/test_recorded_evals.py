"""Recorded evals (phase-2.md §13, D29): replay recorded API responses for the synthetic
documents through the parser (and rules.prefill.build_proposal once it exists).

- Real recordings (tests/evals/recordings/*.json, written by record.py with Luis's evals key)
  are checked field by field against make_docs.DOCS. A recording whose prompt or request no
  longer matches the code fails: re-record it (a prompt change is gated on its evals).
- Until the first recordings are committed, the real-recording test is skipped with that
  reason. The harness itself is tested on SYNTHETIC recordings built from the documents'
  own text (recordings.synthetic_recording); they are never API output.
"""

import io
import json
import uuid
from datetime import date

import pytest
from make_docs import (
    BESCHEID_IDENTIFIERS,
    DOCS,
    DOCS_BY_NAME,
    FAKE_IDENTIFIERS,
    GREST_IDENTIFIERS,
    PROOF_IDENTIFIERS,
    Doc,
    build_pdf,
    doc_pdf,
)
from pypdf import PdfReader
from recordings import (
    RECORDINGS_DIR,
    Requests,
    build_requests,
    eval_settings,
    replay,
    stale_reasons,
    synthetic_recording,
)

from hausbuch.rules.extraction_parse import cost_lines, dwellings, normalize_value
from hausbuch.rules.iban import normalize_iban
from hausbuch.rules.performance.wirtschaftsplan import plan_passable
from hausbuch.rules.tax import registry
from hausbuch.rules.tax.deductions.documents import (
    certified_lines,
    document_candidates,
    sort_statement,
    statement_positions,
)
from hausbuch.schemas.deductions import FinderDocument
from hausbuch.schemas.enums import (
    DocumentSubtype,
    ExtractionKind,
    ExtractionSource,
    PropertyKind,
)
from hausbuch.schemas.extraction import EXTRACTION_MODELS, value_kind
from hausbuch.schemas.proposal import ExistingProperty, PrefillContext
from hausbuch.services.flat_rate_plans import plan_fact

SETTINGS = eval_settings()
# Documents about the owners only, which must never set contains_tenant_data (classify.md).
OWNERS_ONLY = (
    "nebenkostenabrechnung_eigene_wohnung",  # the Mieter there is the household (D681)
    "lohnsteuerbescheinigung",
    "gehaltsabrechnung",
    "einkommensteuerbescheid",
    "vorauszahlungsbescheid",
    "depotauszug",
    "grundbuchauszug",
    "verwaltervertrag",
    "wohnflaechenberechnung",
    "zahlungsnachweis",
    "zahlungsnachweis_transaction_summary",
    "restnutzungsdauer_gutachten",
)


def _real_recordings() -> list:
    paths = sorted(RECORDINGS_DIR.glob("*.json")) if RECORDINGS_DIR.exists() else []
    return [pytest.param(path, id=path.stem) for path in paths]


def _check(doc: Doc, recording: dict) -> None:
    check_result(doc, replay(recording), real=not recording["synthetic"])


def check_result(doc: Doc, result, *, real: bool) -> None:
    """Every check of a recording on its replayed reading (also the Gemini route's,
    test_gemini_replay.py)."""
    assert result.classification.type.value == doc.type
    assert (result.classification.subtype and result.classification.subtype.value) == doc.subtype
    assert result.kind == ExtractionKind(doc.kind)
    # The tenant gate's input: every tenancy-group document sets it (D131), and the owners'
    # own papers do not. A rental-account statement may set it (its rent lines are a tenant's
    # payments), so it is not checked either way.
    if doc.contains_tenant_data:
        assert result.classification.contains_tenant_data is True
    if doc.name in OWNERS_ONLY:
        assert result.classification.contains_tenant_data is False
    wrong = {
        name: (result.values[name].value, expected)
        for name, expected in doc.expected.items()
        if result.values[name].value != expected
    }
    assert wrong == {}, f"{doc.name}: fields read wrong (got, expected): {wrong}"
    stated = [name for name in doc.expected_missing if result.values[name].value is not None]
    assert stated == [], f"{doc.name}: fields not in the document came back: {stated}"
    # A value the document never prints (as_written, D145: the sum of two Bescheide) has no
    # passage to quote; its check is that the cited cost lines sum to it (derive_fields).
    unprinted = doc.as_written
    uncited = [
        name
        for name in doc.expected
        if result.values[name].source is None and name not in unprinted
    ]
    assert uncited == [], f"{doc.name}: values without a page and quote: {uncited}"
    if doc.expected_cost_lines:
        _check_cost_lines(doc, result.values["cost_lines"], real=real)
    if doc.expected_dwellings:
        _check_dwellings(doc, result, real=real)
    if doc.expected_useful_life:
        _check_useful_life(doc, result)
    if doc.expected_lease_terms:
        _check_lease_terms(doc, result)
    if doc.expected_price_renovation:
        _check_price_renovation(doc, result)
    if doc.expected_passable_unknown:
        _check_passable_unknown(doc, result)
    if doc.expected_positions or doc.expected_35a:
        _check_own_home_statement(doc, result, real=real)
    if doc.expected_candidates:
        _check_candidates(doc, result)


def _check_candidates(doc: Doc, result) -> None:
    """Phase 11 step 2 (§6.3): the finder, given the reading as the service reads a stored
    one (stated values, never an address), proposes the expected kinds and amounts."""
    fields = {
        name: value.value
        for name, value in result.values.items()
        if value.value is not None and name not in ("street", "house_number", "postal_code")
    }
    found = document_candidates(
        FinderDocument(
            document_id=uuid.UUID(int=1),
            subtype=DocumentSubtype(doc.subtype),
            received_on=date(2026, 12, 14),
            fields=fields,
        ),
        registry.deductions(2026),
    )
    got = [(f.deduction_key, f.paid and str(f.paid)) for f in found]
    assert got == doc.expected_candidates, f"{doc.name}: candidates {got} from {fields}"


def _check_own_home_statement(doc: Doc, result, *, real: bool) -> None:
    """Phase 11 step 2 (D681): the positions and the printed §35a lines parse as the finder
    parses them, their amounts in document order, and code sorts them into the expected
    classes and labour (rules/tax/deductions/documents.sort_statement). A synthetic recording
    cites only a value printed on one line, which a list never is."""
    positions = statement_positions(result.values["positions"].value)
    certified = certified_lines(result.values["certified_35a"].value)
    if real:
        for name in ("positions", "certified_35a"):
            assert result.values[name].source is not None, f"{doc.name}: {name} uncited"
    want = [str(normalize_value(a, "money")) for _, a in doc.expected_positions]
    assert [str(a) for _, a in positions] == want, f"{doc.name}: positions {positions}"
    want = [str(normalize_value(a, "money")) for _, a, _ in doc.expected_certified]
    assert [str(a) for _, a, _ in certified] == want, f"{doc.name}: §35a lines {certified}"
    sort = sort_statement(positions, certified, registry.deductions(2026))
    got = {c.service_class: c.labour and str(c.labour) for c in sort.classes}
    assert got == doc.expected_35a, f"{doc.name}: §35a classes {got}"
    assert sort.ask == [], f"{doc.name}: positions left to the person {sort.ask}"


def _check_passable_unknown(doc: Doc, result) -> None:
    """Phase 4 D155 (g): a plan that prints no passable split gives the flat-rate check no
    passable part, read exactly as the service reads a stored AI reading."""
    fields = EXTRACTION_MODELS[ExtractionKind.WIRTSCHAFTSPLAN].model_validate(result.values)
    plan = plan_fact(
        fields,
        document_id=uuid.UUID(int=1),
        title=None,
        document_date=None,
        extraction_version=1,
        source=ExtractionSource.AI,
    )
    assert plan is not None, f"{doc.name}: no start read"
    got = plan_passable(plan)
    assert got.monthly is None, f"{doc.name}: a passable part {got} from {result.values}"


def _check_cost_lines(doc: Doc, read, *, real: bool) -> None:
    """D135: the lines parse, sum to the total (derive_fields kept `validates`), and match
    the expected amounts in order and every expected code. A synthetic recording cites only
    a value printed on one line, which a list of lines never is."""
    if real:
        assert read.source is not None, f"{doc.name}: cost_lines without a page and quote"
    assert "validates" in read.checks, f"{doc.name}: cost_lines do not sum: {read.value}"
    lines = cost_lines(read.value)
    got = [(str(line.amount), "vat" if line.vat else line.category) for line in lines]
    want = [(amount, code) for _, amount, code in doc.expected_cost_lines]
    assert [a for a, _ in got] == [a for a, _ in want], f"{doc.name}: cost lines {read.value}"
    wrong = [(g, w) for (_, g), (_, w) in zip(got, want, strict=True) if w and g != w]
    assert wrong == [], f"{doc.name}: cost line codes (got, expected): {wrong}"
    # D145: a notice's line names it as Bescheid 1, 2 or by its share, never by its addressee.
    texts = " ".join(line.text for line in lines)
    named = [fragment for fragment in GREST_IDENTIFIERS if fragment in texts]
    assert named == [], f"{doc.name}: a cost line names {named}"


def _check_dwellings(doc: Doc, result, *, real: bool) -> None:
    """D139: every Wohnung of the list, in order, with its Wohnfläche and MEA as printed and
    no total row; then the pre-fill picks the household's row by the contract's MEA (each
    expected row in turn) and proposes that row's Wohnfläche, never a sum."""
    read = result.values["dwellings"]
    if real:
        assert read.source is not None, f"{doc.name}: dwellings without a page and quote"
    rows = dwellings(read.value)
    got = [
        (
            " ".join(row.label.split()),
            row.area,
            row.mea and f"{row.mea['numerator']}/{row.mea['denominator']}",
        )
        for row in rows
    ]
    assert got == doc.expected_dwellings, f"{doc.name}: dwellings {read.value}"
    prefill = pytest.importorskip("hausbuch.rules.prefill", reason="proposals chunk not merged")
    extraction = EXTRACTION_MODELS[ExtractionKind.GENERAL].model_validate(result.values)
    for _, area, mea in doc.expected_dwellings:
        assert mea is not None
        numerator, denominator = (int(part) for part in mea.split("/"))
        flat = ExistingProperty(
            id=uuid.uuid4(),
            kind=PropertyKind.ETW,
            address={
                "street": doc.expected["street"],
                "house_number": doc.expected["house_number"],
                "postal_code": doc.expected["postal_code"],
                "city": "Berlin",
            },
            build_year=1998,
            notarized_on="2026-02-12",
            purchase_date="2026-04-01",
            purchase_price="289000.00",
            contract_mea={"numerator": numerator, "denominator": denominator},
        )
        context = PrefillContext(
            document_id=uuid.uuid4(), classification=result.classification, properties=[flat]
        )
        records = prefill.build_proposal(ExtractionKind.GENERAL, extraction, context)
        [prop] = [r for r in records if r.key == "property"]
        assert prop.fields["living_area_m2"].value == area, f"{doc.name}: picked for {mea}"


def _check_useful_life(doc: Doc, result) -> None:
    """D147: the pre-fill turns the Gutachten's life and Stichtag into the shorter useful life
    for a flat at its address, counted from the handover and rounded up to whole years."""
    prefill = pytest.importorskip("hausbuch.rules.prefill", reason="proposals chunk not merged")
    assert doc.expected_useful_life is not None
    build_year, handover, tax_year, years = doc.expected_useful_life
    extraction = EXTRACTION_MODELS[ExtractionKind.GENERAL].model_validate(result.values)
    flat = ExistingProperty(
        id=uuid.uuid4(),
        kind=PropertyKind.ETW,
        address={
            "street": doc.expected["street"],
            "house_number": doc.expected["house_number"],
            "postal_code": doc.expected["postal_code"],
            "city": "Berlin",
        },
        build_year=build_year,
        notarized_on="2026-02-12",
        purchase_date=handover,
        purchase_price="289000.00",
    )
    context = PrefillContext(
        document_id=uuid.uuid4(), classification=result.classification, properties=[flat]
    )
    records = prefill.build_proposal(ExtractionKind.GENERAL, extraction, context)
    [life] = [r for r in records if r.key == "tax_input:useful_life"]
    got = (life.fields["tax_year"].value, life.fields["value.years"].value)
    assert got == (tax_year, years), f"{doc.name}: useful life {got}"


def _check_lease_terms(doc: Doc, result) -> None:
    """D152: the clauses come back cited, and code maps them to the new tenancy's
    Nebenkosten arrangement and rent due day."""
    prefill = pytest.importorskip("hausbuch.rules.prefill", reason="proposals chunk not merged")
    uncited = [name for name in doc.clauses if result.values[name].source is None]
    assert uncited == [], f"{doc.name}: clauses without a page and quote: {uncited}"
    extraction = EXTRACTION_MODELS[ExtractionKind.LEASE].model_validate(result.values)
    context = PrefillContext(document_id=uuid.uuid4(), classification=result.classification)
    records = prefill.build_proposal(ExtractionKind.LEASE, extraction, context)
    [tenancy] = [r for r in records if r.key == "tenancy"]
    got = tuple(
        tenancy.fields[name].value if name in tenancy.fields else None
        for name in ("operating_costs_terms", "rent_due_day")
    )
    clauses = {name: result.values[name].value for name in doc.clauses}
    assert got == doc.expected_lease_terms, f"{doc.name}: lease terms {got} from {clauses}"


def _check_price_renovation(doc: Doc, result) -> None:
    """Phase 3 D287: the renovation clause comes back cited, and the pre-fill proposes the
    seller's renovation in the price with the gross, the net computed by code from the gross
    and the printed USt. rate, and the period; the day the price was paid is left to type."""
    prefill = pytest.importorskip("hausbuch.rules.prefill", reason="proposals chunk not merged")
    assert doc.expected_price_renovation is not None
    uncited = [name for name in doc.clauses if result.values[name].source is None]
    assert uncited == [], f"{doc.name}: clauses without a page and quote: {uncited}"
    extraction = EXTRACTION_MODELS[ExtractionKind.PURCHASE_CONTRACT].model_validate(result.values)
    context = PrefillContext(document_id=uuid.uuid4(), classification=result.classification)
    records = prefill.build_proposal(ExtractionKind.PURCHASE_CONTRACT, extraction, context)
    [claim] = [r for r in records if r.key == "tax_input:price_renovation"]
    got = {name: claim.fields[name].value for name in doc.expected_price_renovation}
    assert got == doc.expected_price_renovation, f"{doc.name}: price renovation {got}"
    assert claim.fields["value.amount_net"].derived_from == [
        "renovation_amount",
        "renovation_vat_rate",
    ]
    assert "value.paid_on" not in claim.fields
    assert "value.status" not in claim.fields


def _build_proposal(doc: Doc, result) -> None:
    prefill = pytest.importorskip("hausbuch.rules.prefill", reason="proposals chunk not merged")

    kind = ExtractionKind(doc.kind)
    extraction = EXTRACTION_MODELS[kind].model_validate(result.values)
    context = PrefillContext(document_id=uuid.uuid4(), classification=result.classification)
    records = prefill.build_proposal(kind, extraction, context)
    assert isinstance(records, list)


# --- real recordings ----------------------------------------------------------------


@pytest.mark.parametrize("path", _real_recordings() or [pytest.param(None, id="none-yet")])
def test_real_recording(path):
    if path is None:
        pytest.skip("no live recordings yet: run tests/evals/record.py with the evals key (D29)")
    recording = json.loads(path.read_text())
    assert recording["synthetic"] is False, f"{path.name}: synthetic files never go here"
    doc = DOCS_BY_NAME[recording["doc"]]
    reasons = stale_reasons(recording, build_requests(doc, SETTINGS))
    assert reasons == [], f"{path.name} is stale, re-record it: {reasons}"
    _check(doc, recording)
    _build_proposal(doc, replay(recording))
    if doc.name in SCRUBBED_DOCUMENTS:
        # D103, D129 on the model's real answer: no invented identifier in a stored value or
        # quote.
        stored = _stored(replay(recording))
        for fragment in SCRUBBED_DOCUMENTS[doc.name]:
            assert fragment not in stored, f"{path.name}: {fragment!r} stored"


PAY_DOCUMENTS = ("lohnsteuerbescheinigung", "gehaltsabrechnung")
# The documents whose values and quotes are scrubbed, with the identifiers printed on them.
# The general reading's two documents with a person's data on them (D131, decided 10 Nov
# 2026): the owners' Steuernummer and home address on a Vorauszahlungsbescheid, and the
# applicant's current address on a tenant's Selbstauskunft (the flat's address stays).
GENERAL_IDENTIFIERS = {
    "vorauszahlungsbescheid": ("045/815/08154", "Beispielallee", "34117", "Kassel"),
    "mieterselbstauskunft": ("Ahornweg", "50667"),
    # D681, D96: the own home's address is read to tell it from the let flat's, never stored.
    "nebenkostenabrechnung_eigene_wohnung": ("Birkenweg", "54321", "Beispielstadt"),
}
SCRUBBED_DOCUMENTS = (
    {name: FAKE_IDENTIFIERS for name in PAY_DOCUMENTS}
    | {"einkommensteuerbescheid": BESCHEID_IDENTIFIERS}
    | GENERAL_IDENTIFIERS
    | {"zahlungsnachweis": PROOF_IDENTIFIERS}
    | {"zahlungsnachweis_transaction_summary": PROOF_IDENTIFIERS}
)


def _stored(result) -> str:
    """The replayed values and their quotes as the job stores them, as one JSON text."""
    return json.dumps(
        {k: v.model_dump(mode="json") for k, v in result.values.items()}, ensure_ascii=False
    )


# --- the harness, on synthetic recordings ---------------------------------------------


def _as_written(doc: Doc) -> dict[str, str]:
    """Each expected field as the document text writes it (the line fragment that
    normalizes to the expected value), found by trying the text's own tokens."""
    model = EXTRACTION_MODELS[ExtractionKind(doc.kind)]
    found: dict[str, str] = {}
    lines = [line for page in doc.pages for line in page]
    for name, expected in doc.expected.items():
        kind = value_kind(model, name)
        found[name] = doc.as_written.get(name) or _written(lines, expected, kind)
    for name in doc.expected_missing:
        found[name] = "unbekannt"
    found |= doc.clauses
    if doc.expected_dwellings:
        found["dwellings"] = _dwellings_as_written(doc)
    if doc.expected_positions:
        found["positions"] = "; ".join(f"{t} | {a}" for t, a in doc.expected_positions)
    if doc.expected_certified:
        found["certified_35a"] = "; ".join(f"{t} | {a} | {c}" for t, a, c in doc.expected_certified)
    if doc.expected_cost_lines:
        found["cost_lines"] = "; ".join(
            f"{text} | {amount} | {code or 'other_expense'}"
            for text, amount, code in doc.expected_cost_lines
        )
    return found


def _dwellings_as_written(doc: Doc) -> str:
    """Each expected dwelling as `label | Wohnfläche | MEA | Lage`, the area and MEA as the
    document prints them (the area with its decimal comma), the location left unbekannt."""
    return "; ".join(
        f"{label} | {area.replace('.', ',')} m² | {mea or 'unbekannt'} | unbekannt"
        for label, area, mea in doc.expected_dwellings
    )


def _written(lines: list[str], expected, kind: str) -> str:
    if kind in ("text", "text_list"):
        return "; ".join(expected) if kind == "text_list" else expected
    for line in lines:
        words = line.split()
        for size in range(1, 7):
            for start in range(len(words) - size + 1):
                candidate = " ".join(words[start : start + size]).rstrip(",.:")
                try:
                    if normalize_value(candidate, kind) == expected and candidate in line:
                        return candidate
                except ValueError:
                    continue
    raise AssertionError(f"no text for {expected!r} ({kind})")


@pytest.mark.parametrize("doc", DOCS, ids=[doc.name for doc in DOCS])
def test_harness_replays_a_synthetic_recording(doc):
    requests = build_requests(doc, SETTINGS)
    recording = synthetic_recording(doc, requests, _as_written(doc))
    assert recording["synthetic"] is True
    assert stale_reasons(recording, requests) == []
    _check(doc, recording)


@pytest.mark.parametrize("doc", DOCS, ids=[doc.name for doc in DOCS])
def test_build_proposal_accepts_the_replayed_values(doc):
    """rules.prefill (the proposals chunk) on the replayed values; skipped until it exists."""
    requests = build_requests(doc, SETTINGS)
    _build_proposal(doc, replay(synthetic_recording(doc, requests, _as_written(doc))))


@pytest.mark.parametrize("name", PAY_DOCUMENTS)
def test_pay_documents_store_no_identifier(name):
    """Phase 4b §8.3, D103: the invented identifiers on the two pay documents never reach the
    values or quotes the job stores. Each value here cites its whole page, so every
    identifier on it passes through the scrub; the expected figures still check out."""
    doc = DOCS_BY_NAME[name]
    printed = _printed(doc, FAKE_IDENTIFIERS)
    # both print the IdNr, the birth date, the Personalnummer and the address
    assert {"345 678", "14.03.1988", "731942", "Musterweg", "60311"} <= set(printed)
    _assert_scrubbed(doc, printed)


def test_bescheid_stores_no_identifier():
    """Phase 4b D129: the Einkommensteuerbescheid's invented Steuernummer (both forms), the two
    Identifikationsnummern, the address and the IBAN never reach the values or quotes the
    job stores, while the year and the zvE still check out."""
    doc = DOCS_BY_NAME["einkommensteuerbescheid"]
    printed = _printed(doc, BESCHEID_IDENTIFIERS)
    assert set(printed) == set(BESCHEID_IDENTIFIERS)  # every one is on the page
    _assert_scrubbed(doc, printed)


@pytest.mark.parametrize("name", sorted(GENERAL_IDENTIFIERS))
def test_the_general_reading_stores_no_identifier_or_home_address(name):
    """D131 (decided 10 Nov 2026): the Steuernummer and the owners' home address on a
    Vorauszahlungsbescheid, and the applicant's address on a Selbstauskunft, never reach the
    values or quotes the job stores, even with every value citing its whole page; the flat's
    address, which the reading links by, and the document's date still check out."""
    doc = DOCS_BY_NAME[name]
    printed = _printed(doc, GENERAL_IDENTIFIERS[name])
    assert set(printed) == set(GENERAL_IDENTIFIERS[name])  # every one is on the page
    _assert_scrubbed(doc, printed)


@pytest.mark.parametrize("name", ["zahlungsnachweis", "zahlungsnachweis_transaction_summary"])
def test_the_payment_proof_stores_no_payer_identifier(name):
    """Phase 3 D143: the payer's name, IBAN and customer number on a payment proof never reach
    the values or quotes the job stores, while the payee, the amount, the date and the purpose
    still check out; also on a classified one in English (D149)."""
    doc = DOCS_BY_NAME[name]
    printed = _printed(doc, PROOF_IDENTIFIERS)
    assert set(printed) == set(PROOF_IDENTIFIERS)  # every one is on the page
    _assert_scrubbed(doc, printed)


def test_a_document_typed_by_code_is_never_classified():
    """Phase 3 D143: a payment proof's requests have no classify call, and its replay takes
    the job's own classification; a recording that gains or loses the classify call is
    stale."""
    doc = DOCS_BY_NAME["zahlungsnachweis"]
    requests = build_requests(doc, SETTINGS)
    assert requests.classify is None
    recording = synthetic_recording(doc, requests, _as_written(doc))
    assert recording["classify"] is None
    assert recording["pretyped"] == {"type": "other", "subtype": "payment_proof"}
    assert replay(recording).kind is ExtractionKind.PAYMENT_PROOF
    notar = build_requests(DOCS_BY_NAME["rechnung_notar"], SETTINGS)
    assert stale_reasons(recording, Requests(notar.classify, requests.extract)) == [
        "classify: the document is typed by code now, or no longer"
    ]


def _printed(doc: Doc, fragments: tuple[str, ...]) -> list[str]:
    text = "\n".join(line for page in doc.pages for line in page)
    return [fragment for fragment in fragments if fragment in text]


def _assert_scrubbed(doc: Doc, printed: list[str]) -> None:
    """Each value here cites its whole page, so every identifier on it passes through the
    scrub; the expected figures must still check out."""
    requests = build_requests(doc, SETTINGS)
    recording = synthetic_recording(doc, requests, _as_written(doc))
    for block in recording["extract"][0]["message"]["content"]:
        for citation in block["citations"] or []:
            page = doc.pages[citation["start_page_number"] - 1]
            citation["cited_text"] = "\n".join(page)
    stored = _stored(replay(recording))
    for fragment in printed:
        assert fragment not in stored, fragment
    _check(doc, recording)


def test_stale_recording_is_detected():
    doc = DOCS_BY_NAME["rechnung_notar"]
    requests = build_requests(doc, SETTINGS)
    recording = synthetic_recording(doc, requests, _as_written(doc))
    recording["extract"][0]["prompt_version"] = "0" * 16
    recording["classify"]["request_sha256"] = "0" * 64
    assert stale_reasons(recording, requests) == [
        "classify: request changed (document, model or settings)",
        "extract[0]: prompt changed",
    ]


# --- the documents ----------------------------------------------------------------------


def test_documents_are_deterministic_and_readable():
    for doc in DOCS:
        data = doc_pdf(doc)
        assert data == doc_pdf(doc)
        reader = PdfReader(io.BytesIO(data))
        assert len(reader.pages) == len(doc.pages)
        assert doc.pages[0][0] in reader.pages[0].extract_text()
    assert build_pdf([["a"]]) != build_pdf([["b"]])


def test_a_wrong_value_fails_the_check():
    doc = DOCS_BY_NAME["rechnung_notar"]
    requests = build_requests(doc, SETTINGS)
    written = _as_written(doc) | {"amount_total": "1.100,00"}  # the net, not the total
    with pytest.raises(AssertionError, match="amount_total"):
        _check(doc, synthetic_recording(doc, requests, written))


def test_recorder_needs_the_key(monkeypatch, capsys):
    import record

    monkeypatch.delenv("HAUSBUCH_ANTHROPIC_API_KEY", raising=False)
    assert record.main(["record.py"]) == 2
    assert "not set" in capsys.readouterr().err


def test_expected_values_are_valid_field_values():
    for doc in DOCS:
        model = EXTRACTION_MODELS[ExtractionKind(doc.kind)]
        assert set(doc.expected) <= set(model.model_fields), doc.name
        assert set(doc.expected_missing) <= set(model.model_fields), doc.name
        for name, value in doc.expected.items():
            if value_kind(model, name) == "iban":
                assert normalize_iban(value) == value


def test_verwaltervertrag_betrag_is_the_fee_with_vat():
    """The recorded reading's net fee (30,00 EUR zzgl. MwSt.) becomes Betrag 35.70, computed
    by code after the merge (Luis, 10 Nov 2026)."""
    path = RECORDINGS_DIR / "verwaltervertrag.json"
    result = replay(json.loads(path.read_text()))
    assert result.values["fee_net"].value == "30.00"
    assert result.values["amount_total"].value == "35.70"
    assert result.values["amount_total"].derived_from == ["fee_net", "monthly_fee"]
