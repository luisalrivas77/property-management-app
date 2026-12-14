"""Gemini on Vertex AI (phase 10 §7.59 2, D667): the request in Gemini's shape, the schema
converter on every output schema a job sends, the answer and error mapping on the shapes in
gemini_shapes/ (see its README: documented shapes, not recordings), and the quoted extract.

No network: the client gets a transport and a token source that record what they are given.
"""

import base64
import io
import json
from pathlib import Path

import pytest
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from hausbuch.ai import documents, gemini
from hausbuch.ai.client import (
    GEMINI_VERTEX,
    ModelCallError,
    ModelRequest,
    tier_model,
)
from hausbuch.ai.requests import (
    categorize_household_request,
    categorize_request,
    classify_request,
    classify_schema,
    explain_plan_schema,
    explain_request,
    explain_schema,
    extract_request,
    extract_retry_request,
    household_match_schema,
    judge_request,
    judge_schema,
    load_prompt,
    match_schema,
    names_schema,
)
from hausbuch.evals.reading import eval_settings
from hausbuch.rules.ai_health import AiFailureReason, failure_reason
from hausbuch.rules.extraction_parse import parse_lines
from hausbuch.rules.performance.wirtschaftsplan import printed_passable
from hausbuch.schemas.ai import AiJob
from hausbuch.schemas.enums import ExtractionKind

SHAPES = Path(__file__).parent / "gemini_shapes"
SETTINGS = eval_settings(gemini_project="hausbuch-test-project")
TOKEN = "ya29.SECRET-token-do-not-leak"


def _shape(name: str):
    return json.loads((SHAPES / name).read_text())


class _Transport:
    """Answers each call with the next (status, body) and keeps what it was sent."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[str, dict, dict, float]] = []

    def __call__(self, url, body, headers, timeout):
        self.calls.append((url, body, headers, timeout))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        return answer


def _client(
    *answers, settings=SETTINGS, tokens=None
) -> tuple[gemini.GeminiVertexClient, _Transport]:
    transport = _Transport(*answers)
    client = gemini.GeminiVertexClient(
        settings, transport=transport, tokens=tokens or (lambda: (TOKEN, "adc-project", None))
    )
    return client, transport


def _pdf(pages: list[list[str]]) -> bytes:
    out = io.BytesIO()
    pdf = canvas.Canvas(out, pagesize=A4)
    for lines in pages:
        y = 800
        for line in lines:
            pdf.drawString(60, y, line)
            y -= 18
        pdf.showPage()
    pdf.save()
    return out.getvalue()


def _document(data: bytes) -> dict:
    return documents.document_block(data, documents.PDF, citations=True)


# --- the schema converter ----------------------------------------------------------------

JOB_SCHEMAS = {
    "classify": classify_schema,
    "match": match_schema,
    "household_match": household_match_schema,
    "explain": explain_schema,
    "judge": judge_schema,
    "explain_plan": explain_plan_schema,
    "name": names_schema,
    "extract_quoted": lambda: gemini.quoted_schema(["title", "document_date"]),
}
ALLOWED_KEYS = {
    "type",
    "description",
    "enum",
    "required",
    "minItems",
    "maxItems",
    "minimum",
    "maximum",
    "properties",
    "propertyOrdering",
    "items",
    "nullable",
    "anyOf",
}


def _walk(node: dict):
    yield node
    for child in (node.get("properties") or {}).values():
        yield from _walk(child)
    if "items" in node:
        yield from _walk(node["items"])
    for child in node.get("anyOf") or []:
        yield from _walk(child)


@pytest.mark.parametrize("name", JOB_SCHEMAS)
def test_every_job_schema_converts_to_vertex_form(name):
    """No $ref, $defs, title, additionalProperties or null type is left; every node has an
    upper-case type; every object keeps its properties' order and required list."""
    source = JOB_SCHEMAS[name]()
    converted = gemini.response_schema(source)
    assert "$ref" not in json.dumps(converted) and "$defs" not in json.dumps(converted)
    for node in _walk(converted):
        assert set(node) <= ALLOWED_KEYS, (name, set(node) - ALLOWED_KEYS)
        assert node.get("type") in {"STRING", "INTEGER", "NUMBER", "BOOLEAN", "ARRAY", "OBJECT"}
        if node["type"] == "OBJECT":
            assert node["propertyOrdering"] == list(node["properties"])
            assert set(node.get("required", [])) <= set(node["properties"])
        if "enum" in node:
            assert node["type"] == "STRING"
    assert converted["propertyOrdering"] == list(source["properties"])


def test_nullable_references_become_nullable_enums():
    judge = gemini.response_schema(judge_schema())["properties"]["interval"]
    assert judge == {
        "type": "STRING",
        "enum": ["monthly", "quarterly", "yearly"],
        "nullable": True,
    }
    subtype = gemini.response_schema(classify_schema())["properties"]["subtype"]
    assert subtype["nullable"] is True and "purchase_contract" in subtype["enum"]
    category = gemini.response_schema(match_schema())["properties"]["allocations"]["items"]
    assert (
        category["properties"]["category"]["enum"]
        == match_schema()["$defs"]["AllocationCategory"]["enum"]
    )


def test_converter_refuses_what_it_cannot_express():
    with pytest.raises(ValueError):
        gemini.response_schema({"$ref": "#/$defs/Missing"})
    with pytest.raises(ValueError):
        gemini.response_schema(
            {"$defs": {"A": {"type": "object", "properties": {"a": {"$ref": "#/$defs/A"}}}},
             "$ref": "#/$defs/A"}
        )  # fmt: skip
    with pytest.raises(ValueError):
        gemini.response_schema({"type": ["string", "integer"]})
    assert gemini.response_schema({"type": ["string", "null"]}) == {
        "type": "STRING",
        "nullable": True,
    }
    assert gemini.response_schema({"const": "x"}) == {"type": "STRING", "enum": ["x"]}


# --- prepare and the request body ----------------------------------------------------------


def test_prepare_names_the_tier_model_and_leaves_claude_untouched():
    classify = classify_request(SETTINGS, _document(_pdf([["Rechnung"]])))
    claude_hash = classify.sha256()
    prepared = gemini.prepare(classify, SETTINGS)
    assert prepared.provider == GEMINI_VERTEX
    assert prepared.model == "gemini_vertex/gemini-4-hydrogen"
    assert prepared.inference_geo == "eu"
    assert prepared.prompt_version == classify.prompt_version  # only extract's prompt changes
    assert classify.sha256() == claude_hash  # the builder's request is unchanged
    assert prepared.sha256() != claude_hash
    assert gemini.prepare(prepared, SETTINGS) == prepared  # idempotent


@pytest.mark.parametrize(
    ("request_of", "tier"),
    [
        (lambda s: categorize_request(s, {"a": 1}, hard=False), "extract"),
        (lambda s: categorize_request(s, {"a": 1}, hard=True), "hard"),
        (lambda s: categorize_household_request(s, {"a": 1}, hard=False), "classify"),
        (lambda s: categorize_household_request(s, {"a": 1}, hard=True), "extract"),
        (lambda s: judge_request(s, {"a": 1}), "classify"),
        (lambda s: explain_request(s, {"a": 1}), "classify"),
    ],
)
def test_each_builder_names_its_tier(request_of, tier):
    request = request_of(SETTINGS)
    assert request.tier == tier
    assert request.model == tier_model("anthropic", SETTINGS, tier)  # Claude's model as before
    assert gemini.prepare(request, SETTINGS).model == tier_model(GEMINI_VERTEX, SETTINGS, tier)


def test_hard_tier_defaults_to_carbon():
    assert tier_model(GEMINI_VERTEX, SETTINGS, "hard") == "gemini_vertex/gemini-4-carbon"
    custom = eval_settings(gemini_model_extract="gemini-4-argon")
    assert tier_model(GEMINI_VERTEX, custom, "extract") == "gemini_vertex/gemini-4-argon"


def test_body_maps_parts_schema_and_room_to_think():
    data = _pdf([["Rechnung Nr. 1"]])
    request = gemini.prepare(classify_request(SETTINGS, _document(data)), SETTINGS)
    body = request.body()
    assert body["model"] == "gemini_vertex/gemini-4-hydrogen"
    assert body["systemInstruction"] == {"parts": [{"text": load_prompt("classify").text}]}
    (turn,) = body["contents"]
    assert turn["role"] == "user"
    pdf, properties, text = turn["parts"]
    assert pdf == {
        "inlineData": {"mimeType": "application/pdf", "data": base64.b64encode(data).decode()}
    }
    assert properties == {"text": "The household's let properties: none recorded."}  # D681
    assert text == {"text": "Classify this document."}
    config = body["generationConfig"]
    # Claude's 300 tokens would be spent on thinking (Hydrogen, 13 Dec 2026)
    assert config["maxOutputTokens"] == gemini.MIN_OUTPUT_TOKENS
    assert config["thinkingConfig"] == {"thinkingLevel": "low"}
    assert config["responseMimeType"] == "application/json"
    assert config["responseSchema"] == gemini.response_schema(classify_schema())


def test_an_image_travels_inline_too():
    block = documents.document_block(b"\x89PNG fake", "image/png", citations=True)
    part = gemini.request_body(gemini.prepare(classify_request(SETTINGS, block), SETTINGS))[
        "contents"
    ][0]["parts"][0]
    assert part == {
        "inlineData": {"mimeType": "image/png", "data": base64.b64encode(b"\x89PNG fake").decode()}
    }


def test_extract_asks_pages_and_quotes_and_keeps_its_room():
    kind = ExtractionKind.GENERAL
    request = extract_request(SETTINGS, kind, _document(_pdf([["Brief"]])))
    assert request.fields and request.tier == "extract"
    prepared = gemini.prepare(request, SETTINGS)
    assert prepared.system.startswith(load_prompt("extract").text.rstrip())
    assert prepared.system.endswith(load_prompt("extract_quoted").text)
    assert prepared.prompt_version != request.prompt_version
    assert prepared.output_schema == gemini.quoted_schema(request.fields)
    config = prepared.body()["generationConfig"]
    assert config["maxOutputTokens"] == 16000
    assert "thinkingConfig" not in config  # medium effort: the model's own default
    retry = gemini.prepare(extract_retry_request(request), SETTINGS)
    assert retry.body()["generationConfig"]["maxOutputTokens"] == 32000
    assert retry.body()["generationConfig"]["thinkingConfig"] == {"thinkingLevel": "low"}


# --- the client: URL, token, answers --------------------------------------------------------


def test_send_posts_to_the_eu_endpoint_with_the_token_and_maps_the_answer():
    client, transport = _client((200, _shape("ok_json.json")))
    request = classify_request(SETTINGS, _document(_pdf([["Rechnung"]])))
    response = client.send(request)
    ((url, body, headers, timeout),) = transport.calls
    assert url == (
        "https://aiplatform.eu.rep.googleapis.com/v1/projects/hausbuch-test-project/"
        "locations/eu/publishers/google/models/gemini-4-hydrogen:generateContent"
    )
    assert headers["Authorization"] == f"Bearer {TOKEN}"
    assert "model" not in body
    assert body == {k: v for k, v in client.prepare(request).body().items() if k != "model"}
    assert timeout == SETTINGS.ai_timeout_s
    assert json.loads(response.text)["type"] == "invoice"  # the thought part is left out
    assert response.stop_reason == "end_turn"
    assert response.model == "gemini_vertex/gemini-4-hydrogen"
    assert response.inference_geo == "eu"
    assert (response.input_tokens, response.output_tokens, response.cache_read_tokens) == (
        1830 - 1024,
        41 + 96,
        1024,
    )
    assert response.request_id == "resp-ok-1"
    assert TOKEN not in repr(client)


def test_the_credentials_project_serves_when_none_is_set():
    client, transport = _client((200, _shape("ok_json.json")), settings=eval_settings())
    client.send(classify_request(SETTINGS, _document(_pdf([["x"]]))))
    assert "/projects/adc-project/" in transport.calls[0][0]


def test_a_europe_region_uses_its_own_host():
    settings = eval_settings(gemini_project="hausbuch-test-project", gemini_location="europe-west4")
    client, transport = _client((200, _shape("ok_json.json")), settings=settings)
    client.send(classify_request(settings, _document(_pdf([["x"]]))))
    assert transport.calls[0][0].startswith(
        "https://europe-west4-aiplatform.googleapis.com/v1/projects/hausbuch-test-project/"
        "locations/europe-west4/"
    )


def test_max_tokens_with_a_continuation_token_is_a_cut_off_answer():
    """13 Dec 2026, Hydrogen: no text, MAX_TOKENS, a continuationToken: the job's max_tokens
    path (an extract is sent again with more room), never an answer."""
    client, _ = _client((200, _shape("max_tokens.json")))
    response = client.send(classify_request(SETTINGS, _document(_pdf([["x"]]))))
    assert response.stop_reason == "max_tokens"
    assert response.blocks == [] and response.text == ""
    assert response.output_tokens == 20 and response.input_tokens == 12


@pytest.mark.parametrize("name", ["blocked_prompt.json", "safety.json"])
def test_a_blocked_or_unsafe_answer_is_a_refusal(name):
    client, _ = _client((200, _shape(name)))
    response = client.send(classify_request(SETTINGS, _document(_pdf([["x"]]))))
    assert response.stop_reason == "refusal"
    assert response.text == ""


@pytest.mark.parametrize(
    ("name", "status", "retryable", "limit", "reason"),
    [
        ("error_429_shared.json", 429, True, False, AiFailureReason.UNREACHABLE),
        ("error_429_per_minute.json", 429, True, False, AiFailureReason.UNREACHABLE),
        ("error_429_daily_quota.json", 429, True, True, AiFailureReason.LIMIT),
        ("error_403_billing.json", 403, True, False, AiFailureReason.UNREACHABLE),
        ("error_403_billing_disabled.json", 403, False, True, AiFailureReason.LIMIT),
        ("error_403_permission.json", 403, False, False, AiFailureReason.AUTH),
        ("error_401.json", 401, False, False, AiFailureReason.AUTH),
        ("error_404_model.json", 404, False, False, AiFailureReason.ERROR),
        ("error_400.json", 400, False, False, AiFailureReason.ERROR),
        ("error_503.json", 503, True, False, AiFailureReason.UNREACHABLE),
    ],
)
def test_error_answers_map_to_the_jobs_and_the_bar(name, status, retryable, limit, reason):
    client, _ = _client((status, _shape(name)))
    with pytest.raises(ModelCallError) as caught:
        client.send(classify_request(SETTINGS, _document(_pdf([["x"]]))))
    error = caught.value
    assert (error.status, error.retryable, error.limit) == (status, retryable, limit)
    assert (
        failure_reason(limit=error.limit, status=error.status, retryable=error.retryable) is reason
    )
    assert error.__cause__ is None and error.__context__ is None
    # the body is never kept: the message is fixed text
    assert (
        str(error)
        == f"model call failed ({'retryable' if retryable else 'terminal'}, status {status})"
    )


def test_a_non_json_error_page_still_maps():
    client, _ = _client((502, None))
    with pytest.raises(ModelCallError) as caught:
        client.send(classify_request(SETTINGS, _document(_pdf([["x"]]))))
    assert caught.value.retryable and caught.value.status == 502


@pytest.mark.parametrize("exc", [TimeoutError(), ConnectionError()])
def test_no_answer_is_retryable(exc):
    client, _ = _client(exc)
    with pytest.raises(ModelCallError) as caught:
        client.send(classify_request(SETTINGS, _document(_pdf([["x"]]))))
    assert (caught.value.retryable, caught.value.status) == (True, None)


@pytest.mark.parametrize(
    ("retryable", "status", "reason"),
    [(False, 401, AiFailureReason.AUTH), (True, None, AiFailureReason.UNREACHABLE)],
)
def test_credential_failures_are_model_call_errors(retryable, status, reason):
    def tokens():
        raise gemini.CredentialsError(retryable=retryable)

    client, transport = _client(tokens=tokens)
    with pytest.raises(ModelCallError) as caught:
        client.send(classify_request(SETTINGS, _document(_pdf([["x"]]))))
    assert (caught.value.retryable, caught.value.status) == (retryable, status)
    assert failure_reason(limit=False, status=status, retryable=retryable) is reason
    assert transport.calls == []


def test_no_project_anywhere_is_a_terminal_error():
    client, transport = _client(settings=eval_settings(), tokens=lambda: (TOKEN, None, None))
    with pytest.raises(ModelCallError) as caught:
        client.send(classify_request(SETTINGS, _document(_pdf([["x"]]))))
    assert (caught.value.retryable, caught.value.status) == (False, None)
    assert transport.calls == []


def test_a_persons_credentials_send_their_quota_project():
    """Local evals run on a person's own ADC, which bill a quota project (google-auth's
    x-goog-user-project); the VM's service account has none and sends no such header."""
    client, transport = _client(
        (200, _shape("max_tokens.json")), tokens=lambda: (TOKEN, "adc-project", "quota-1")
    )
    client.send(classify_request(SETTINGS, _document(_pdf([["x"]]))))
    assert transport.calls[0][2]["x-goog-user-project"] == "quota-1"
    client, transport = _client((200, _shape("max_tokens.json")))
    client.send(classify_request(SETTINGS, _document(_pdf([["x"]]))))
    assert "x-goog-user-project" not in transport.calls[0][2]


def test_the_extract_retry_waits_longer():
    client, transport = _client((200, _shape("max_tokens.json")))
    request = extract_retry_request(
        extract_request(SETTINGS, ExtractionKind.GENERAL, _document(_pdf([["x"]])))
    )
    client.send(request)
    assert transport.calls[0][3] == request.timeout_s


# --- the quoted extract (D667) --------------------------------------------------------------

PAGES = [
    ["Stadtwerke Musterstadt", "Rechnungsdatum: 03.02.2027", "Betreff: Jahresabrechnung Strom"],
    ["Rechnungsbetrag: 1.234,56 EUR", "Kunden-Nr. 4711"],
]


def _answer(entries: list[dict]) -> dict:
    text = json.dumps({"fields": entries}, ensure_ascii=False)
    return {
        "candidates": [
            {"content": {"role": "model", "parts": [{"text": text}]}, "finishReason": "STOP"}
        ],
        "usageMetadata": {"promptTokenCount": 3000, "candidatesTokenCount": 120},
        "modelVersion": "gemini-4-hydrogen",
        "responseId": "resp-extract",
    }


def _extract(entries: list[dict], kind=ExtractionKind.INVOICE, pages=PAGES):
    request = extract_request(SETTINGS, kind, _document(_pdf(pages)))
    client, _ = _client((200, _answer(entries)))
    response = client.send(request)
    return request, response, parse_lines(response.blocks, kind)


def test_a_quote_found_on_its_page_cites_and_one_not_found_goes_to_review():
    request, response, values = _extract(
        [
            {"field": "document_date", "value": "03.02.2027", "page": 1,
             "quote": "Rechnungsdatum: 03.02.2027"},
            # the right figure, but quoted from the wrong page: not cited
            {"field": "amount_total", "value": "1.234,56 EUR", "page": 1,
             "quote": "Rechnungsbetrag: 1.234,56 EUR"},
            # a quote that is not in the document at all
            {"field": "title", "value": "Stromrechnung", "page": 1,
             "quote": "Stromrechnung Januar"},
            {"field": "sender", "value": "unbekannt", "page": 0, "quote": ""},
        ]
    )  # fmt: skip
    assert values["document_date"].confidence == "high"
    assert values["document_date"].source.page == 1
    assert values["document_date"].source.quote == "Rechnungsdatum: 03.02.2027"
    assert values["amount_total"].source is None and values["amount_total"].confidence == "low"
    assert values["title"].source is None and values["title"].confidence == "low"
    assert values["sender"].value is None
    # the stored raw text is the answer as Claude's lines, never the JSON with its quotes
    assert response.text.splitlines()[0] == "document_date: 03.02.2027"
    assert "quote" not in response.text


def test_the_page_counts_within_the_chunk_and_quotes_forgive_spacing_only():
    _, _, values = _extract(
        [
            {"field": "amount_total", "value": "1.234,56 EUR", "page": 2,
             "quote": "Rechnungsbetrag:\n1.234,56  EUR"},
            {"field": "document_date", "value": "03.02.2027", "page": 1,
             "quote": "Rechnungsdatum: 03.02.2028"},
        ]
    )  # fmt: skip
    assert values["amount_total"].source.page == 2
    assert values["amount_total"].confidence == "high"
    assert values["document_date"].source is None  # one digit differs


@pytest.mark.parametrize(
    ("lines", "quote"),
    [
        # a table: the header's „umlagefähig“ one line up from the row's amounts
        (
            ["umlagefähig nicht umlagefähig", "Hausgeld monatlich 230,00 120,00"],
            "umlagefähig Hausgeld monatlich 230,00",
        ),
        # the „nicht“ the model's quote left out
        (["davon nicht umlagefähig 120,00 EUR"], "umlagefähig 120,00 EUR"),
    ],
)
def test_the_citation_is_the_pages_lines_so_a_passable_part_reads_as_printed(lines, quote):
    """The quote is kept as the page's own whole lines (rules.quote_check.quote_lines), so the
    Wirtschaftsplan's printed „davon umlagefähig“ reads the document's line, never the model's
    shortened string, and finds nothing passable here."""
    amount = quote.split()[-2] if quote.endswith("EUR") else quote.split()[-1]
    _, _, values = _extract(
        [{"field": "hausgeld_umlagefaehig_monthly", "value": amount, "page": 1, "quote": quote}],
        kind=ExtractionKind.WIRTSCHAFTSPLAN,
        pages=[lines],
    )
    value = values["hausgeld_umlagefaehig_monthly"]
    assert value.source is not None and value.source.quote in ("\n".join(lines), lines[0])
    assert quote not in value.source.quote.splitlines()
    assert printed_passable(value) is None


def test_a_footnote_mark_read_as_a_digit_is_not_high():
    """`Kaltmiete² 850,00 EUR` read as 2.850,00: quoted with the mark as a digit it is not
    found; quoted as printed, the page's line holds no 2850 — never high."""
    pages = [["Kaltmiete² 850,00 EUR"]]
    for quote in ("Kaltmiete2 850,00 EUR", "Kaltmiete² 850,00 EUR"):
        _, _, values = _extract(
            [{"field": "cold_rent", "value": "2.850,00", "page": 1, "quote": quote}],
            kind=ExtractionKind.LEASE,
            pages=pages,
        )
        assert values["cold_rent"].confidence != "high", quote


@pytest.mark.parametrize(
    "answer",
    [
        {"candidates": "x"},
        {"candidates": ["x"]},
        {"candidates": [{"content": {"parts": ["x"]}, "finishReason": "STOP"}]},
        {"candidates": [{"content": {"parts": "x"}}]},
        {"candidates": [{"content": [], "finishReason": "STOP"}]},
        {"candidates": [{"content": {"parts": []}, "finishReason": ["STOP"]}]},
        {"candidates": [], "usageMetadata": []},
    ],
)
def test_a_wrongly_shaped_answer_is_sent_again(answer):
    client, _ = _client((200, answer))
    with pytest.raises(ModelCallError) as caught:
        client.send(classify_request(SETTINGS, _document(_pdf([["x"]]))))
    assert caught.value.retryable and caught.value.status == 200


def test_values_outside_the_asked_fields_and_odd_entries_are_dropped():
    _, response, values = _extract(
        [
            {"field": "not_a_field", "value": "x", "page": 1, "quote": "Stadtwerke"},
            "garbage",
            {"field": "document_date", "value": "03.02.\n2027", "page": True,
             "quote": "Rechnungsdatum: 03.02.2027"},
        ]
    )  # fmt: skip
    assert "not_a_field" not in response.text
    assert values["document_date"].value is not None
    assert values["document_date"].source is None  # a boolean is no page


@pytest.mark.parametrize("text", ["not json", "[]", '{"fields": 3}'])
def test_an_answer_of_another_shape_gives_no_field(text):
    request = extract_request(SETTINGS, ExtractionKind.INVOICE, _document(_pdf(PAGES)))
    answer = _answer([])
    answer["candidates"][0]["content"]["parts"][0]["text"] = text
    client, _ = _client((200, answer))
    response = client.send(request)
    assert response.blocks == [] and response.text == ""
    assert parse_lines(response.blocks, ExtractionKind.INVOICE) == {}


@pytest.mark.parametrize("finish", ["MAX_TOKENS", "SAFETY"])
def test_a_cut_off_or_refused_extract_keeps_no_text(finish):
    """Only the rebuilt lines are ever kept: the partial JSON of a cut-off or refused extract
    (its quotes may hold an identifier the line scrubs never read) gives no text at all."""
    request = extract_request(SETTINGS, ExtractionKind.INVOICE, _document(_pdf(PAGES)))
    answer = _answer([{"field": "sender", "value": "x", "page": 1, "quote": "IdNr 12 345 678 901"}])
    answer["candidates"][0]["content"]["parts"][0]["text"] = answer["candidates"][0]["content"][
        "parts"
    ][0]["text"][:-3]
    answer["candidates"][0]["finishReason"] = finish
    client, _ = _client((200, answer))
    response = client.send(request)
    assert response.blocks == [] and response.text == ""
    assert response.stop_reason in ("max_tokens", "refusal")


def test_an_image_has_no_page_text_so_nothing_is_cited():
    block = documents.document_block(b"\x89PNG fake", "image/png", citations=True)
    request = extract_request(SETTINGS, ExtractionKind.INVOICE, block)
    client, _ = _client(
        (200, _answer([{"field": "document_date", "value": "03.02.2027", "page": 1,
                        "quote": "Rechnungsdatum: 03.02.2027"}]))
    )  # fmt: skip
    values = parse_lines(client.send(request).blocks, ExtractionKind.INVOICE)
    assert values["document_date"].source is None
    assert values["document_date"].confidence == "low"


def test_a_non_extract_answer_is_kept_as_its_text():
    request = ModelRequest(
        job=AiJob.EXPLAIN,
        model="claude-haiku-5-5",
        prompt_version="v",
        system="s",
        content=[{"type": "text", "text": "x"}],
        max_tokens=400,
    )
    client, _ = _client((200, _answer([])))
    response = client.send(request)
    assert json.loads(response.text) == {"fields": []}
