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

import json

import flag_cases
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

from hausbuch.ai.gemini import GeminiVertexClient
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


def test_the_live_eval_script_scores_each_job_beside_claude(monkeypatch, capsys):
    """tests/evals/gemini_eval.py, its transport scripted from the document (no network): one
    document through classify and extract, the fifteen judge cases (each answered with the
    case's own kind), the honest explanation recordings (each answered with Claude's recorded
    text), scored beside the Claude recordings; it refuses to run without the opt-in."""
    import gemini_eval

    doc = DOCS_BY_NAME["rechnung_notar"]
    judged = [
        json.dumps(
            {"kind": c.kind, "interval": c.interval, "confidence": "high", "reason": "synthetic"}
        )
        for c in gemini_eval.CASES
    ]
    explained = [
        json.loads(p.read_text())["text"]
        for p in sorted((gemini_eval.RECORDINGS_DIR / "explain").glob("honest__*.json"))
    ]
    flagged = json.dumps(
        {
            "flags": [
                {
                    "line": i,
                    "kind": c.kind,
                    "cited_text": c.line["counterparty_name"],
                    "reason_de": "synthetic",
                    "confidence": 0.9,
                }
                for i, c in enumerate(flag_cases.CASES, start=1)
                if c.kind is not None
            ]
        }
    )
    # --probe sends the first judge case and the first explanation once before the scoring
    judge_answers = iter([judged[0], *judged])
    explain_texts = iter([explained[0], *explained])
    probed: list[str] = []

    def transport(url, body, headers, timeout):
        probed.append(url.rsplit("/", 1)[1])
        schema = body["generationConfig"]["responseSchema"]["properties"]
        if "fields" in schema:
            return 200, extract_answer(doc, _as_written(doc))
        if "contains_tenant_data" in schema:
            return 200, classify_answer(doc)
        if "names" in schema:  # --probe's payee name
            text = json.dumps({"names": [{"id": 1, "name": "Mustermarkt"}]})
        elif "flags" in schema:  # the flag batch (probe and score): each case's own kind
            text = flagged
        else:
            text = next(judge_answers) if "kind" in schema else next(explain_texts)
        return 200, {
            "candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]
        }

    def client(settings):
        return GeminiVertexClient(settings, transport=transport, tokens=lambda: ("t", "p-1", None))

    assert gemini_eval.main(["gemini_eval.py", doc.name]) == 2  # no opt-in
    monkeypatch.setenv("HAUSBUCH_GEMINI_EVAL", "1")
    monkeypatch.setenv("HAUSBUCH_GEMINI_PROJECT", "hausbuch-test-project")
    monkeypatch.setattr(gemini_eval, "make_client", client)
    assert gemini_eval.main(["gemini_eval.py", "--probe", doc.name]) == 0
    out = capsys.readouterr().out
    probe = out.split("Probe:")[1].split("Per job")[0]
    for job in ("classify", "extract", "hard", "judge", "explain", "name", "flag"):
        assert f"  {job}: gemini_vertex/" in probe and "HTTP 200" in probe, job
    # the hard tier's probe went to the hard model (Carbon by default)
    assert probed[2] == "gemini-4-carbon:generateContent"
    table = out.split("Per job")[1].split("Gemini usage")[0]
    lines = {line.split()[0]: line for line in table.splitlines() if line.startswith("  ")}
    total = len(doc.expected)
    assert f"{total}/{total} (100 %)" in lines["extract"]
    assert lines["classify"].split("|")[0].strip().endswith("1/1 (100 %)")
    assert "15/15 (100 %)" in lines["judge"]
    assert "match" in lines and "categorize_eval.py" in lines["match"]
    # the flag batch answered with each case's own kind: every positive, no negative flagged
    assert lines["flag_pos"].split("|")[0].strip().endswith("20/20 (100 %)")
    assert lines["flag_neg"].split("|")[0].strip().endswith("14/14 (100 %)")
    assert lines["flag_amb"].split("|")[0].strip().endswith("6/6 (100 %)")
    # answered with Claude's own recorded texts, both sides score the same
    gemini_side, claude_side = lines["explain"].split("|")
    assert gemini_side.split()[1] == claude_side.split()[0]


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
