"""The Gemini route's reading on every synthetic eval document (phase 10 §7.59 2, D667).

Each document's requests are built as the document_read job builds them, prepared for Gemini
and answered by a scripted transport in Gemini's JSON shape: every field as the document
writes it, with its page and the source line as the quote (gemini_answers). The answer goes
through the real GeminiVertexClient (the quote check against the generated PDF's own text
layer, the rebuild into cited lines) and the job's parsing and merge, and must pass every check
a Claude recording passes (test_recorded_evals.check_result): right values, every value cited.
SYNTHETIC: this tests the route's code, never the model; the live comparison is
tests/evals/gemini_eval.py.

The scrub tests quote each value's whole page, so every identifier on it passes through the
Gemini route's stored quotes and raw text, which must hold none.
"""

import pytest
from gemini_answers import classify_answer, extract_answer, scripted_client
from make_docs import DOCS, DOCS_BY_NAME, Doc
from recordings import (
    EVAL_PROPERTIES,
    Replay,
    _pretyped_classification,
    build_requests,
    eval_settings,
    pretyped,
)
from test_recorded_evals import (
    SCRUBBED_DOCUMENTS,
    _as_written,
    _printed,
    _stored,
    check_result,
)

from hausbuch.ai.requests import parse_classification
from hausbuch.evals.reading import chunk_values, merged_values
from hausbuch.rules.extraction_parse import SCRUBBED_KINDS, extraction_kind, scrubber
from hausbuch.schemas.enums import ExtractionKind

SETTINGS = eval_settings(gemini_project="hausbuch-test-project")


def _gemini_reading(doc: Doc, *, whole_pages: bool = False) -> tuple[Replay, list[str]]:
    """The doc read through the Gemini client; also the raw texts ai_call would store."""
    requests = build_requests(doc, SETTINGS)
    typed = pretyped(doc)
    raw: list[str] = []
    if typed is not None:
        classification = _pretyped_classification(typed)
    else:
        client = scripted_client(SETTINGS, classify_answer(doc))
        response = client.send(requests.classify)
        classification = parse_classification(response.text)
    kind = extraction_kind(classification.type, classification.subtype)
    as_written = _as_written(doc)
    chunks = []
    for index, (offset, request) in enumerate(requests.extract):
        answer = extract_answer(doc, as_written if index == 0 else {}, whole_pages=whole_pages)
        response = scripted_client(SETTINGS, answer).send(request)
        raw.append(response.text)
        chunks.append(
            chunk_values(
                kind, response, offset, subtype=classification.subtype, properties=EVAL_PROPERTIES
            )
        )
    merged = merged_values(kind, chunks, subtype=classification.subtype)
    return Replay(classification, kind, merged), raw


@pytest.mark.parametrize("doc", DOCS, ids=[doc.name for doc in DOCS])
def test_the_gemini_route_reads_every_document_with_verified_quotes(doc):
    result, _ = _gemini_reading(doc)
    check_result(doc, result, real=False)
    cited = [v for v in result.values.values() if v.source is not None]
    assert cited and all("cited" in v.checks for v in cited)


@pytest.mark.parametrize("name", sorted(SCRUBBED_DOCUMENTS))
def test_the_gemini_route_stores_no_identifier(name):
    """D103, D129, D131, D143 on the Gemini route: with every quote a whole page, no printed
    identifier survives in a stored value or quote, nor in the raw text once the job's scrub
    for the kind has run (the raw text is the answer as lines, never the JSON)."""
    doc = DOCS_BY_NAME[name]
    printed = _printed(doc, SCRUBBED_DOCUMENTS[name])
    assert printed
    result, raw = _gemini_reading(doc, whole_pages=True)
    stored = _stored(result)
    for fragment in printed:
        assert fragment not in stored, fragment
    check_result(doc, result, real=False)
    if result.kind in SCRUBBED_KINDS:
        scrub = scrubber(result.kind, reference_year=None)
        for text in raw:
            for fragment in printed:
                assert fragment not in scrub(text), fragment


def test_a_quote_from_another_page_is_not_cited():
    """The route's whole point (D667): a value whose quote is not on the page it names comes
    out without a source, so its confidence is low and it goes to review."""
    doc = DOCS_BY_NAME["rechnung_notar"]
    requests = build_requests(doc, SETTINGS)
    (offset, request), *_ = requests.extract
    answer = extract_answer(doc, _as_written(doc), page_shift=1)
    response = scripted_client(SETTINGS, answer).send(request)
    values = chunk_values(ExtractionKind(doc.kind), response, offset)
    stated = [v for v in values.values() if v.value is not None]
    assert stated and all(v.source is None and v.confidence == "low" for v in stated)
